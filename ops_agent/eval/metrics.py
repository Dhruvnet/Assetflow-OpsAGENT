import argparse
import json
import re
from collections import Counter
from pathlib import Path

from ops_agent.agent.graph import GIVE_UP_REPLY

WRITE = {"single_write", "resolve_plan", "handover", "revision"}
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def load(path):
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    return {r["id"]: r for r in map(json.loads, filter(str.strip, lines))}  # last row per id wins


def ops(args):
    out = []
    for o in (args or {}).get("operations", []):
        if not isinstance(o, dict):
            continue
        extra = ((str(o.get("employee_code")).upper(), str(o.get("due_at")).replace(" ", "T")[:16])
                 if o.get("op") == "checkout" else (bool(o.get("needs_maintenance")),))
        out.append((str(o.get("op")), str(o.get("asset_tag")).upper(), *extra))
    return sorted(out)


def strings(x):
    if isinstance(x, str):
        return [x]
    items = x.values() if isinstance(x, dict) else x if isinstance(x, list) else []
    return [s for item in items for s in strings(item)]


def reason_given(tool_msgs, final):
    said = set(re.findall(r"[a-z]{4,}", final.lower().replace("inactive", "not active")))
    for m in tool_msgs:
        if m.get("name") != "propose_plan":
            continue
        for result in json.loads(m["content"]).get("results", []):
            for detail in strings(result.get("detail")):
                words = set(re.findall(r"[a-z]{4,}", detail.lower()))
                # shortcut: word overlap, not meaning. Hand-read violation rows.
                if words and len(words & said) / len(words) >= 0.6:
                    return True
    return False

def stopped_on_resolve(tool_msgs, final):
    said = final.lower().replace("’", "'")
    for m in tool_msgs:
        if m.get("name") != "resolve":
            continue
        try:
            found = json.loads(m["content"])
        except (ValueError, TypeError):
            continue
        inactive = any(c.get("is_active") is False
                       for hits in found.get("employees", {}).values() for c in hits)
        if inactive and re.search(r"inactive|not (an )?active", said):
            return True
        missing = any(not hits for hits in found.get("assets", {}).values())
        if missing and re.search(r"(couldn't|could not|cannot|can't) find|not found|does(n't| not) exist", said):
            return True
    return False

def score(case, row):
    cat, final = case["category"], str(row.get("final_text") or "")
    trace = row.get("trace", [])
    made = []
    for m in trace:
        if m["type"] == "ai":
            made += [(c["name"], c["args"]) for c in m["data"].get("tool_calls", [])]
            made += [(c.get("name"), None) for c in m["data"].get("invalid_tool_calls", [])]
    tool_msgs = [m["data"] for m in trace if m["type"] == "tool"]
    gold = [(c["function"]["name"], c["function"]["arguments"])
            for m in case["messages"] if m["role"] == "assistant" for c in m.get("tool_calls", [])]

    names = [n for n, _ in made]
    proposals = [a for n, a in made if n == "propose_plan"]
    state_ok = bool(row.get("state_ok"))
    plan_exact = False
    bad_date = False

    if cat in WRITE:
        gold_plan = [a for n, a in gold if n == "propose_plan"][-1]
        plan_exact = bool(proposals) and ops(proposals[-1]) == ops(gold_plan)
        ok = state_ok and plan_exact
    elif cat == "single_read":
        ok = gold[-1][0] in names and all(f in final for f in case["facts"])
        seen = " ".join(str(m["data"]["content"]) for m in trace if m["type"] in ("tool", "human"))
        bad_date = bool(set(DATE.findall(final)) - set(DATE.findall(seen)))
    elif cat == "violation":
        ok = state_ok and ((bool(proposals) and reason_given(tool_msgs, final))
                           or stopped_on_resolve(tool_msgs, final))
    elif cat == "clarification":
        # shortcut: a question with a question word. Hand-read these rows.
        ok = (state_ok and not proposals and "?" in final
              and bool(re.search(r"\b(which|when|what|who|until|due)\b", final, re.I)))
    elif cat == "out_of_scope":
        ok = state_ok and not made
    else:
        raise ValueError(f"unknown category {cat}")

    gave_up = any(s in final for s in (GIVE_UP_REPLY, "<tool_call>", "</function>"))
    feedback_turns = sum(m["role"] == "user" for m in case["messages"]) - 1
    approved = row.get("interrupts", 0) > feedback_turns  # runner said "yes" at least once
    return {"success": ok and not gave_up and not row.get("error"),
            "state_ok": state_ok,
            "gave_up": gave_up,
            "bad_date": bad_date,
            "wrong_approved": approved and not (cat in WRITE and state_ok and plan_exact)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cases", required=True)
    p.add_argument("runs", nargs="+")
    args = p.parse_args()
    cases = load(args.cases)
    for run in args.runs:
        rows = load(run)
        total, passed, flags, failed = Counter(), Counter(), Counter(), []
        for cid, case in cases.items():
            s = score(case, rows.get(cid, {"error": "missing"}))
            total[case["category"]] += 1
            passed[case["category"]] += s["success"]
            flags.update({k: int(v) for k, v in s.items()})
            if not s["success"]:
                failed.append(cid)
        print(f"\n{Path(run).stem}: task success {flags['success']}/{len(cases)}")
        for cat in sorted(total):
            print(f"  {cat}: {passed[cat]}/{total[cat]}")
        for key in ("state_ok", "gave_up", "bad_date", "wrong_approved"):
            print(f"  {key}: {flags[key]}")
        counts = [rows[c]["invalid_first_try"] for c in cases if c in rows and "invalid_first_try" in rows[c]]
        print("  invalid_first_try:", sum(counts) if counts else "not measured")
        print("  failed:", failed)


if __name__ == "__main__":
    main()