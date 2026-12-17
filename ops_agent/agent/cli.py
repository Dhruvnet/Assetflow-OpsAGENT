import asyncio
import sys
import logging
logging.basicConfig(level=logging.WARNING)

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from ops_agent.agent.graph import APPROVE, build_graph
from ops_agent.api_client import AssetFlowClient
from ops_agent.approval import approve
from ops_agent.agent.llm import get_llm
from ops_agent.agent.prompts import system_prompt
from ops_agent.settings import ROOT, Env, load_agent_config


def show_plan(pending):
    print("\nProposed plan (nothing has changed yet):")
    for line in pending["lines"]:
        print(f"  - {line}")
    print(f"  Expires: {pending['expires_at']}")


async def run():
    env, config = Env(), load_agent_config()
    role = config["role"]
    approver = AssetFlowClient(
        env.assetflow_base_url, env.assetflow_approver_username, env.assetflow_approver_password
    )
    client = MultiServerMCPClient(
        {role: {"command": sys.executable, "args": ["-m", f"ops_agent.mcp_server.{role}"],
                "transport": "stdio", "cwd": str(ROOT)}}
    )
    async with client.session(role) as session:  # one server process for the whole chat
        graph = build_graph(
            get_llm(config, env), await load_mcp_tools(session), MemorySaver(),
            max_steps=config["max_steps"],
        )
        thread = {"configurable": {"thread_id": "cli"}}
        messages = [SystemMessage(system_prompt())]
        print(f"AssetFlow agent ({role}). Type a request, or 'exit'.")
        while True:
            try:
                text = (await asyncio.to_thread(input, "\nyou> ")).strip()
            except EOFError:
                break
            if text in ("", "exit", "quit"):
                break
            messages.append(HumanMessage(text))
            payload, messages = messages, []  # the checkpointer keeps the history
            try:
                result = await graph.ainvoke({"messages": payload, "steps": 0, "pending": None}, thread)
                while "__interrupt__" in result:
                    pending = result["__interrupt__"][0].value
                    show_plan(pending)
                    answer = await asyncio.to_thread(input, "Apply? yes / no / or type a change> ")
                    if answer.strip().lower() in APPROVE:
                        res = await approve(approver, pending["plan_id"], "cli:local")
                        if not res["ok"]:
                            print(f"\nNot approved by server: {res.get('detail')}")
                            answer = "no"
                    result = await graph.ainvoke(Command(resume=answer), thread)
            except Exception as exc:
                if "429" in str(exc):
                    print("\nGroq rate limit hit. Wait ~1 min, then retry.")
                else:
                    print(f"\nError: {type(exc).__name__}: {str(exc)[:300]}")
                continue
            print(f"\n{result['messages'][-1].content}")
    await approver.aclose()

if __name__ == "__main__":
    asyncio.run(run())