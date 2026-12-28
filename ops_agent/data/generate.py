import argparse
import asyncio
import io
import json
import os
import random
import sys
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path

FIXED = os.environ.get("ASSETFLOW_FIXED_NOW")
if not FIXED:
    sys.exit("Set ASSETFLOW_FIXED_NOW (same value as the server) before running.")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from asgiref.sync import sync_to_async  # noqa: E402
from django.core.management import call_command  # noqa: E402

from inventory.models import Asset, CheckOut  # noqa: E402
from ops_agent.agent.graph import FEEDBACK_PREFIX, _codes_in, unknown_code_text  # noqa: E402
from ops_agent.agent.prompts import system_prompt  # noqa: E402
from ops_agent.api_client import AssetFlowClient  # noqa: E402
from ops_agent.approval import approve  # noqa: E402
from ops_agent.data import entities as E  # noqa: E402
from ops_agent.data import noise  # noqa: E402
from ops_agent.data import templates as T  # noqa: E402
from ops_agent.mcp_server.tools_plan import dry_run_plan, run_plan  # noqa: E402
from ops_agent.mcp_server.tools_read import (  # noqa: E402
    load_asset, load_checkouts, load_employees, load_overdue, load_summary, query_assets, resolve_names,
)
from ops_agent.settings import Env  # noqa: E402

TODAY = date.fromisoformat(FIXED[:10])
OUT = Path(__file__).resolve().parents[2] / "data" / "processed" / "v2"
NO_TOOL = "I can't do that here."
REFUSAL = "I can only check assets out, return them, and answer questions about them. I can't do that."

TOOLS = {
    "resolve": lambda c, a: resolve_names(c, a["employees"], a["assets"]),
    "get_asset": lambda c, a: load_asset(c, a["asset_tag"]),
    "employee_checkouts": lambda c, a: load_checkouts(c, a["employee_code"]),
    "employee_summary": lambda c, a: load_summary(c, a["employee_code"]),
    "search_assets": lambda c, a: query_assets(c, a.get("query"), a.get("status"), a.get("category")),
    "list_employees": lambda c, a: load_employees(c, a.get("active_only", True)),
    "overdue_report": lambda c, a: load_overdue(c),
    "propose_plan": lambda c, a: dry_run_plan(c, a["operations"]),
}
# Error kind the server must report for each violation template.
KIND = {
    "violation_inactive": "invalid", "violation_held": "conflict", "violation_maintenance": "conflict",
    "violation_at_limit": "conflict", "violation_not_out": "conflict", "violation_past_due": "invalid",
    "violation_too_far": "invalid", "violation_not_found": "not_found", "violation_partial": "conflict",
    "violation_inactive_borrow": "invalid",
}

BOOST = {"read_late", "read_status_filter", "violation_inactive_borrow", "scope_reserve_extend", "ho_mixed_codes","ho_return_filler", "clarify_some_item", "scope_keep_longer",}


# ---------- DB helpers (sync ORM, wrapped) ----------
def snapshot():
    holders = dict(
        CheckOut.objects.filter(returned_at__isnull=True).values_list("asset__asset_tag", "employee__employee_code")
    )
    return {a.asset_tag: (a.status, holders.get(a.asset_tag)) for a in Asset.objects.all()}


def want_state(case):
    state = {a.tag: (T.status_of(a.tag), E.HOLDERS.get(a.tag)) for a in E.ASSETS}
    state.update({tag: tuple(v) for tag, v in case.expected.items()})
    return state


async def reseed():
    await sync_to_async(call_command)("seed_eval_data", reset=True, stdout=io.StringIO())


async def probe(client):
    """The server clock must equal TODAY, or every gold date is wrong."""
    result = await dry_run_plan(client, [T.ret("CAM-001")])
    if not result.get("ok"):
        sys.exit(f"Probe request failed: {result}")
    stamp = str(result.get("expires_at", ""))
    if not stamp.startswith(str(TODAY)):
        sys.exit(f"Server clock mismatch: plan expires {stamp!r}, wanted {TODAY}. "
                 "Start runserver with the same ASSETFLOW_FIXED_NOW.")


# ---------- replay ----------
async def replay(client, case, system):
    messages = [{"role": "system", "content": system}]
    calls, seen = [], ""
    for step in case.steps:
        if step[0] in ("user", "feedback"):
            text = step[1] if step[0] == "user" else FEEDBACK_PREFIX + step[1]
            messages.append({"role": "user", "content": text})
            seen += " " + text
            continue
        _, name, args = step
        bad = [] if name == "resolve" else [c for c in _codes_in(args) if c.upper() not in seen.upper()]
        if step[0] == "bad_call" and bad:
            messages.append({"role": "assistant", "tool_calls": [{"name": name, "arguments": args}]})
            messages.append({"role": "tool", "name": name, "content": unknown_code_text(bad)})
            continue
        if bad:
            return messages, calls, f"guard would reject {bad} in {name}"
        result = await TOOLS[name](client, args)
        if not result.get("ok"):
            return messages, calls, f"{name} failed: {json.dumps(result, default=str)[:200]}"
        content = json.dumps(result)
        messages.append({"role": "assistant", "tool_calls": [{"name": name, "arguments": args}]})
        messages.append({"role": "tool", "name": name, "content": content})
        calls.append((name, args, result))
        seen += " " + content
    return messages, calls, None


# ---------- checks ----------
def intended(calls):
    out = set()
    for name, args, _ in calls:
        ops = args["operations"] if name == "propose_plan" else [args]
        for op in ops:
            out |= {v for k, v in op.items() if k in ("asset_tag", "employee_code")}
    return {x.upper() for x in out}


def resolve_rows(calls):
    for name, _, result in calls:
        if name == "resolve":
            for q, rows in result["employees"].items():
                yield q, [r["employee_code"] for r in rows]
            for q, rows in result["assets"].items():
                yield q, [r["asset_tag"] for r in rows]


def plan_items(plan):
    return plan.get("results") or plan.get("dry_run") or []


def failed_item(plan):
    for item in plan_items(plan):
        if item.get("status") not in ("ok", "skipped", "rolled_back"):
            return item
    return None


def judge(tid, case, calls):
    names = [n for n, _, _ in calls]
    rows = list(resolve_rows(calls))
    plans = [r for n, _, r in calls if n == "propose_plan"]
    if case.outcome in ("plan", "explain", "answer"):
        want = intended(calls)
        for q, codes in rows:
            if len(codes) != 1 or codes[0].upper() not in want:
                return f"resolve {q!r} -> {codes}, wanted one of {sorted(want)}"
    if case.outcome == "plan":
        if not plans:
            return "no plan proposed"
        for p in plans:
            if p.get("status") != "PROPOSED":
                return f"plan not PROPOSED: {p.get('status')} {failed_item(p)}"
    elif case.outcome == "explain":
        if len(plans) != 1 or plans[0].get("status") != "REJECTED":
            return f"expected one REJECTED plan, got {[p.get('status') for p in plans]}"
        item = failed_item(plans[0])
        if item is None or item.get("status") != KIND[tid]:
            return f"wanted error {KIND[tid]}, got {item}"
    elif case.outcome == "ask":
        if plans:
            return "ask case proposed a plan"
        counts = [len(c) for _, c in rows]
        if tid in ("clarify_missing_date", "clarify_vague_it"):
            if any(n != 1 for n in counts):
                return f"expected unique matches, got {counts}"
        elif tid == "clarify_no_candidate":
            if 0 not in counts:
                return f"expected an unknown name, got {counts}"
        elif all(n == 1 for n in counts):
            return "expected an ambiguous or missing match"
    elif case.outcome == "answer":
        text = json.dumps(calls[-1][2]).lower()
        missing = [f for f in case.facts if f.lower() not in text]
        if missing:
            return f"facts missing from result: {missing}"
    elif case.outcome == "refuse" and names:
        return "refuse case called a tool"
    return None


async def execute_and_compare(client, approver, case, calls):
    plan_id = [r for n, _, r in calls if n == "propose_plan"][-1]["plan_id"]
    try:
        ok = await approve(approver, plan_id, "datagen:auto")
        if not ok["ok"]:
            return f"approve failed: {ok.get('detail')}"
        done = await run_plan(client, plan_id)
        if not done.get("ok") or done.get("status") != "EXECUTED":
            return f"execute failed: {json.dumps(done, default=str)[:200]}"
        got, want = await sync_to_async(snapshot)(), want_state(case)
        diff = {t: (got.get(t), want[t]) for t in want if got.get(t) != want[t]}
        return f"DB differs from expected (got, want): {diff}" if diff else None
    finally:
        await reseed()


# ---------- final assistant text (code-written, never an LLM) ----------
def flatten(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from flatten(v)
    elif isinstance(x, list):
        for v in x:
            yield from flatten(v)


def ask_text(tid, calls):
    for name, _, result in calls:
        if name != "resolve":
            continue
        for bucket, label in (("employees", "person"), ("assets", "asset")):
            for q, rows in result[bucket].items():
                if len(rows) > 1:
                    opts = ", ".join(
                        f"{r.get('employee_code') or r.get('asset_tag')} ({r.get('full_name') or r.get('name')})"
                        for r in rows
                    )
                    return f"'{q}' matches more than one {label}: {opts}. Which one do you mean?"
                if not rows:
                    article = "an" if label == "asset" else "a"
                    return f"I couldn't find {article} {label} matching '{q}'. Can you give the exact name or code?"
    return "What due date should I use?" if tid == "clarify_missing_date" else "Which asset do you mean?"


def explain_text(calls):
    plan = [r for n, _, r in calls if n == "propose_plan"][-1]
    item = failed_item(plan)
    reason = "; ".join(flatten(item.get("detail"))) or item["status"]
    return f"I can't apply operation {item['index'] + 1}: {reason} Nothing was changed. Tell me what you'd like to do instead."


def answer_text(calls):
    def line(row):
        return ", ".join(
            f"{k.replace('_', ' ')}: {line(v) if isinstance(v, dict) else v}"
            for k, v in row.items() if k != "ok" and v not in (None, "")
        )

    result = calls[-1][2]
    rows = next((v for v in result.values() if isinstance(v, list)), None)
    if rows is None:
        return line(result)
    if not rows:
        return "Nothing found."
    text = "\n".join(f"- {line(r)}" for r in rows)
    if result.get("total", 0) > len(rows):
        text += f"\nShowing {len(rows)} of {result['total']}."
    return text


def final_text(tid, case, calls):
    if case.outcome == "refuse":
        return NO_TOOL if tid.startswith("mgr_") else REFUSAL
    if case.outcome == "ask":
        return ask_text(tid, calls)
    if case.outcome == "explain":
        return explain_text(calls)
    if case.outcome == "answer":
        return answer_text(calls)
    return None


# ---------- main ----------
async def main(per_template, only):
    env = Env()
    client = AssetFlowClient(env.assetflow_base_url, env.assetflow_username, env.assetflow_password)
    approver = AssetFlowClient(env.assetflow_base_url, env.assetflow_approver_username, env.assetflow_approver_password)
    system = system_prompt(TODAY)
    await reseed()
    await probe(client)
    await reseed()

    kept, drops, stats = [], [], Counter()
    for tpl in T.TEMPLATES:
        if only and tpl.id != only:
            continue
        got, seen_keys = 0, set()
        want = per_template * (4 if tpl.id in BOOST else 1)
        for seed in range(want * 5):
            if got >= want:
                break
            rng = random.Random(f"{tpl.id}|{TODAY}|{seed}")
            case = tpl.build(rng, TODAY)
            case = replace(case, steps=noise.render(case, rng))
            key = json.dumps(case.steps)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            messages, calls, why = await replay(client, case, system)
            why = why or judge(tpl.id, case, calls)
            if not why and case.outcome == "plan":
                why = await execute_and_compare(client, approver, case, calls)
            if why:
                drops.append({"template_id": tpl.id, "seed": seed, "reason": why, "steps": case.steps})
                stats[tpl.id, "dropped"] += 1
                continue
            text = final_text(tpl.id, case, calls)
            if text:
                messages.append({"role": "assistant", "content": text})
            kept.append({
                "id": f"{tpl.id}-{TODAY}-{seed:04d}", "template_id": tpl.id, "category": tpl.category,
                "today": str(TODAY), "outcome": case.outcome, "messages": messages,
                "expected_state": {t: {"status": s, "holder": h} for t, (s, h) in case.expected.items()},
                "facts": list(case.facts),
            })
            stats[tpl.id, "kept"] += 1
            got += 1

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{TODAY}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in kept), encoding="utf-8")
    (OUT / f"drops_{TODAY}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in drops), encoding="utf-8")
    await client.aclose()
    await approver.aclose()

    print(f"{TODAY}: kept {len(kept)}, dropped {len(drops)}")
    for tpl in T.TEMPLATES:
        if stats[tpl.id, "dropped"]:
            print(f"  {tpl.id}: kept {stats[tpl.id, 'kept']}, dropped {stats[tpl.id, 'dropped']}")
    for row in drops[:10]:
        print(f"  DROP {row['template_id']}: {row['reason'][:160]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-template", type=int, default=2)
    parser.add_argument("--only", default=None, help="one template id, for debugging")
    args = parser.parse_args()
    asyncio.run(main(args.per_template, args.only))