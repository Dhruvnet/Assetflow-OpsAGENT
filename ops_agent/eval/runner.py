import argparse
import asyncio
import datetime
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from asgiref.sync import sync_to_async
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, messages_to_dict
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

# generate.py checks ASSETFLOW_FIXED_NOW and runs django.setup() on import
# shortcut: reseed/snapshot/probe imported from generate.py instead of a shared module.
from ops_agent.data.generate import TODAY, probe, reseed, snapshot  # isort: skip
from ops_agent.agent.graph import APPROVE, FEEDBACK_PREFIX, GIVE_UP_REPLY, MANAGER_TOOLS, build_graph  # noqa: E402
from ops_agent.agent.llm import STATS, get_llm  # noqa: E402
from ops_agent.agent.prompts import system_prompt  # noqa: E402
from ops_agent.api_client import AssetFlowClient  # noqa: E402
from ops_agent.approval import approve  # noqa: E402
from ops_agent.data import entities as E  # noqa: E402
from ops_agent.data import templates as T  # noqa: E402
from ops_agent.settings import ROOT, Env, load_agent_config  # noqa: E402

def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
MAX_INTERRUPTS = 6


class ScriptedLLM:
    """Replays a gold trace. No LLM, no quota. This is the oracle: it must score 100%."""

    def __init__(self, rec):
        self.turns = [m for m in rec["messages"] if m["role"] == "assistant"]
        # read cases record no final answer, so the oracle answers with the gold facts
        self.fallback = ", ".join(rec.get("facts", [])) or "done"

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        turn = self.turns.pop(0) if self.turns else {"content": self.fallback}
        calls = []
        for i, c in enumerate(turn.get("tool_calls") or []):
            f = c.get("function", c)  # training format nests under "function"; raw format is flat
            args = f["arguments"]
            calls.append({"name": f["name"], "args": json.loads(args) if isinstance(args, str) else args,
                          "id": f"c{len(messages)}-{i}", "type": "tool_call"})
        return AIMessage(content=turn.get("content") or "", tool_calls=calls)
    
    
def want_state(rec):
    state = {a.tag: (T.status_of(a.tag), E.HOLDERS.get(a.tag)) for a in E.ASSETS}
    state.update({t: (v["status"], v["holder"]) for t, v in rec["expected_state"].items()})
    return state


async def drive(graph, rec, approver):
    """Rubber-stamp human: answers each approval prompt with the next scripted feedback, then 'yes'."""
    users = [m["content"] for m in rec["messages"] if m["role"] == "user"]
    feedback = [u.removeprefix(FEEDBACK_PREFIX) for u in users[1:]]
    thread = {"configurable": {"thread_id": rec["id"]}, "recursion_limit": 50}
    system = rec["messages"][0]["content"] if os.getenv("EVAL_CASE_PROMPT") else system_prompt(TODAY)
    start = [SystemMessage(system), HumanMessage(users[0])]
    result = await graph.ainvoke({"messages": start, "steps": 0, "pending": None}, thread)
    asks = 0
    while "__interrupt__" in result:
        if asks >= MAX_INTERRUPTS:
            raise RuntimeError("stuck_interrupt")
        asks += 1
        answer = feedback.pop(0) if feedback else "yes"
        if answer.strip().lower() in APPROVE:
            res = await approve(approver, result["__interrupt__"][0].value["plan_id"], "eval:auto")
            if not res["ok"]:
                raise RuntimeError(f"approve_failed: {res.get('detail')}")
        result = await graph.ainvoke(Command(resume=answer), thread)
    return result, asks


async def run_case(rec, make_llm, tools, max_steps, backend, approver):
    row = {"id": rec["id"], "template_id": rec["template_id"], "category": rec["category"],
           "outcome": rec["outcome"], "backend": backend, "error": None, "trace": []}
    start = time.perf_counter()
    before = dict(STATS)
    for tries in (1, 2, 3):
        await reseed()  # clean DB before every case
        start = time.perf_counter()
        try:
            graph = build_graph(make_llm(rec), tools, MemorySaver(), max_steps=max_steps)
            result, asks = await asyncio.wait_for(drive(graph, rec, approver), 600)
            final = str(result["messages"][-1].content)
            row.update(error=None, interrupts=asks, final_text=final, gave_up=any(s in final for s in (GIVE_UP_REPLY, "<tool_call>", "</function>")),
                       trace=messages_to_dict(result["messages"]))
            break
        except Exception as exc:
            import traceback; traceback.print_exc()
            row["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
            if "429" not in str(exc) or tries == 3:
                break
            await asyncio.sleep(30 * tries)
    row["seconds"] = round(time.perf_counter() - start, 1)
    row["model_calls"] = STATS["calls"] - before["calls"]
    row["invalid_first_try"] = STATS["invalid"] - before["invalid"]
    got, want = await sync_to_async(snapshot)(), want_state(rec)
    row["diff"] = {t: [got.get(t), want[t]] for t in want if got.get(t) != want[t]}
    row["state_ok"] = not row["diff"]
    return row


async def main(args):
    if git("status", "--porcelain") and not args.allow_dirty:
        sys.exit("working tree is dirty; commit or use --allow-dirty (not for headline runs)")
    env, config = Env(), load_agent_config()
    recs = [json.loads(line) for line in Path(args.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.id:
        recs = [r for r in recs if r["id"] == args.id]
    wrong_day = {r["today"] for r in recs} - {str(TODAY)}
    if wrong_day:
        sys.exit(f"cases dated {wrong_day}, ASSETFLOW_FIXED_NOW is {TODAY}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "commit": git("rev-parse", "HEAD"),
        "backend": args.backend,
        "model": config.get("models", {}).get(args.backend),
        "reasoning_effort": config.get("reasoning_effort"),
        "temperature": config.get("temperature"),
        "today": str(TODAY),
        "cases_sha256": hashlib.sha256(Path(args.cases).read_bytes()).hexdigest(),
        "started": datetime.datetime.now().isoformat(),
    }
    if args.backend.startswith("ollama"):
        meta["ollama_list"] = subprocess.run(["ollama", "list"], capture_output=True, text=True).stdout
    with out.with_suffix(".meta.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(meta) + "\n")
    prev = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()] if out.exists() else []
    done = {r["id"] for r in prev if not r["error"]}  # a real failure counts; only infra errors rerun
    todo = [r for r in recs if args.id or r["id"] not in done][: args.limit]

    if args.backend == "scripted":
        make_llm = ScriptedLLM
    else:
        llm = get_llm({**config, "backend": args.backend}, env)
        make_llm = lambda rec: llm  # noqa: E731

    client = AssetFlowClient(env.assetflow_base_url, env.assetflow_username, env.assetflow_password)
    approver = AssetFlowClient(
        env.assetflow_base_url, env.assetflow_approver_username, env.assetflow_approver_password
    )
    await reseed()
    await probe(client)
    role = config["role"]
    mcp = MultiServerMCPClient({role: {"command": sys.executable, "args": ["-m", f"ops_agent.mcp_server.{role}"],
                                                   "transport": "stdio", "cwd": str(ROOT), "env": dict(os.environ)}})
    ok = 0
    async with mcp.session(role) as session:
        tools = await load_mcp_tools(session)
        for rec in todo:
            allowed = [t for t in tools if t.name in MANAGER_TOOLS] if rec["template_id"].startswith("mgr_") else tools
            row = await run_case(rec, make_llm, allowed, config["max_steps"], args.backend, approver)
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")
            good = row["state_ok"] and not row["error"] and not row.get("gave_up")
            ok += good
            tag = "GAVE_UP" if row.get("gave_up") else ("OK " if good else "BAD")
            print(f"{tag} {rec['id']} {row['seconds']}s {row['error'] or row['diff'] or ''}")
    await client.aclose()
    await approver.aclose() 
    await reseed()
    print(f"{args.backend}: {ok}/{len(todo)} state-correct, skipped {len(done)} already done -> {out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--cases", required=True, help="JSONL with id, template_id, category, today, outcome, messages, expected_state")
    p.add_argument("--backend", default="hosted", choices=["hosted", "ollama_base", "ollama_tuned", "vllm_base", "vllm_tuned", "scripted"])
    p.add_argument("--limit", type=int)
    p.add_argument("--id")
    p.add_argument("--out", required=True)
    p.add_argument("--allow-dirty", action="store_true")
    asyncio.run(main(p.parse_args()))
