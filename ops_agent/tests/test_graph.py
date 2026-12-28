import asyncio
import json

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from pydantic import Field

from ops_agent.agent.graph import _repair_codes, _unknown_codes, as_dict, build_graph

pytestmark = pytest.mark.anyio

NAMES = {"EMP001": "Riya Sharma", "EMP006": "Priya Nair"}
ASSETS = {"CAM-003": "Sony FX3", "CAM-001": "Sony A7 III", "LAP-004": "MacBook Air 13"}


class ScriptedLLM(BaseChatModel):
    """Replies from a list, in order. An Exception in the list is raised instead."""

    replies: list = Field(default_factory=list)
    seen: list = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ChatResult(generations=[ChatGeneration(message=reply)])


def call(name, args, id="c1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id}])


def blocks(data):
    """Shape of what the MCP adapter returns."""
    return [{"type": "text", "text": json.dumps(data)}]


BAD = "CAM-999"  # valid format, so it passes the guard; the fake server rejects it


class World:
    """Fake MCP tools plus a record of everything that happened."""

    def __init__(self):
        self.calls, self.executed, self.plans = [], [], 0
        self.free = []  # what search_assets returns

    def tools(self):
        world = self

        @tool
        async def resolve(employees: list[str], assets: list[str]) -> list:
            """resolve"""
            world.calls.append("resolve")
            return blocks({
                "ok": True,
                "employees": {c: [{"employee_code": c, "full_name": NAMES[c]}] for c in employees if c in NAMES},
                "assets": {t: [{"asset_tag": t, "name": ASSETS[t]}] for t in assets if t in ASSETS},
            })

        @tool
        async def overdue_report() -> list:
            """overdue"""
            world.calls.append("overdue_report")
            return blocks({"ok": True, "total": 1, "overdue": [{"asset_tag": "CAM-003"}]})

        @tool
        async def search_assets(
            query: str | None = None, status: str | None = None, category: str | None = None
        ) -> list:
            """search"""
            world.calls.append("search_assets")
            return blocks({"ok": True, "total": len(world.free), "assets": world.free})

        @tool
        async def propose_plan(operations: list[dict]) -> list:
            """propose"""
            world.calls.append("propose_plan")
            world.plans += 1
            bad = any(o["asset_tag"] == BAD for o in operations)
            return blocks({
                "ok": True, "plan_id": f"p{world.plans}", "expires_at": "soon",
                "status": "REJECTED" if bad else "PROPOSED",
                "results": [
                    {"index": i, "status": "conflict", "detail": {"asset_tag": "Asset is not available for checkout."}}
                    if bad else {"index": i, "status": "ok"}
                    for i in range(len(operations))
                ],
            })

        @tool
        async def execute_plan(plan_id: str) -> list:
            """execute"""
            world.calls.append("execute_plan")
            world.executed.append(plan_id)
            return blocks({"ok": True, "plan_id": plan_id, "status": "EXECUTED", "results": []})

        return [resolve, overdue_report, search_assets, propose_plan, execute_plan]


HANDOVER = [
    {"op": "return", "asset_tag": "CAM-003", "condition_note": "cracked lens", "needs_maintenance": True},
    {"op": "checkout", "asset_tag": "CAM-001", "employee_code": "EMP001", "due_at": "2026-12-18T18:00:00"},
    {"op": "checkout", "asset_tag": "LAP-004", "employee_code": "EMP006", "due_at": "2026-12-18T18:00:00"},
]
THREAD = {"configurable": {"thread_id": "t"}}


def start(replies, **options):
    world, llm = World(), ScriptedLLM(replies=replies)
    graph = build_graph(llm, world.tools(), MemorySaver(), **options)
    return world, llm, graph


CODES = " ".join(sorted({v for op in HANDOVER for k, v in op.items() if k in ("asset_tag", "employee_code")}))


def first_turn(text=None):
    text = text or f"handover: {CODES}"
    return {"messages": [SystemMessage("sys"), HumanMessage(text)], "steps": 0, "pending": None}


async def test_three_op_handover_runs_only_after_approval():
    world, llm, graph = start([
        call("resolve", {"employees": ["EMP001", "EMP006"], "assets": ["CAM-003"]}),
        call("propose_plan", {"operations": HANDOVER}, "c2"),
    ])

    result = await graph.ainvoke(first_turn(), THREAD)

    assert world.executed == []
    shown = result["__interrupt__"][0].value
    assert shown["plan_id"] == "p1"
    assert "CHECK OUT CAM-001 (Sony A7 III) to EMP001 (Riya Sharma)" in shown["lines"][1]
    assert "RETURN CAM-003 (Sony FX3) -> MAINTENANCE: cracked lens" == shown["lines"][0]

    result = await graph.ainvoke(Command(resume="yes"), THREAD)

    assert world.executed == ["p1"]
    assert result["messages"][-1].content.startswith("Done.")


async def test_no_changes_nothing():
    world, _, graph = start([call("propose_plan", {"operations": HANDOVER})])
    await graph.ainvoke(first_turn(), THREAD)

    result = await graph.ainvoke(Command(resume="no"), THREAD)

    assert world.executed == [] and "execute_plan" not in world.calls
    assert result["messages"][-1].content == "Cancelled. Nothing was changed."


async def test_feedback_discards_plan_and_model_proposes_again():
    world, llm, graph = start([
        call("propose_plan", {"operations": HANDOVER[:1]}),
        call("propose_plan", {"operations": HANDOVER[1:2]}, "c2"),
    ])
    await graph.ainvoke(first_turn(), THREAD)

    result = await graph.ainvoke(Command(resume="make it Monday instead"), THREAD)

    assert "Monday" in llm.seen[-1][-1].content  # the model saw the feedback
    assert result["__interrupt__"][0].value["plan_id"] == "p2"
    await graph.ainvoke(Command(resume="yes"), THREAD)
    assert world.executed == ["p2"]  # p1 never ran


async def test_rejected_plan_is_explained_and_never_executed():
    world, _, graph = start([
        call("propose_plan", {"operations": [{"op": "return", "asset_tag": BAD}]}),
        AIMessage("That asset is not checked out."),
    ])

    result = await graph.ainvoke(first_turn(f"return {BAD}"), THREAD)

    assert "__interrupt__" not in result
    assert world.executed == []
    assert world.plans == 1  # it really reached the server and was REJECTED there
    assert result["messages"][-1].content == "That asset is not checked out."


async def test_model_cannot_call_execute_plan():
    world, _, graph = start([call("execute_plan", {"plan_id": "p9"}), AIMessage("ok")])

    result = await graph.ainvoke(first_turn(), THREAD)

    assert world.executed == [] and "execute_plan" not in world.calls
    assert "unknown_tool" in result["messages"][-2].content


async def test_identical_call_in_one_turn_is_blocked():
    world, _, graph = start([
        call("overdue_report", {}), call("overdue_report", {}, "c2"), AIMessage("done"),
    ])

    await graph.ainvoke(first_turn(), THREAD)

    assert world.calls.count("overdue_report") == 1


async def test_step_limit_stops_the_loop():
    world, _, graph = start(
        [call("search_assets", {"query": q}, q) for q in "abc"], max_steps=2
    )

    result = await graph.ainvoke(first_turn(), THREAD)

    assert world.calls.count("search_assets") == 2
    assert "step limit" in result["messages"][-1].content


async def test_malformed_call_gets_one_repair_attempt():
    world, llm, graph = start([
        Exception("Error code: 400 - tool_use_failed"),
        AIMessage("Here you go."),
    ])

    result = await graph.ainvoke(first_turn(), THREAD)

    assert result["messages"][-1].content == "Here you go."
    assert "malformed" in llm.seen[1][-1].content


async def test_three_malformed_calls_give_up():
    _, llm, graph = start([Exception("tool_use_failed") for _ in range(3)])

    result = await graph.ainvoke(first_turn(), THREAD)

    assert len(llm.seen) == 3  # all 3 attempts used, no more
    assert "could not form a valid tool call" in result["messages"][-1].content


async def test_other_model_errors_are_not_swallowed():
    _, _, graph = start([Exception("rate limited")])

    with pytest.raises(Exception, match="rate limited"):
        await graph.ainvoke(first_turn(), THREAD)


async def test_auto_approve_executes_without_asking():
    world, _, graph = start([call("propose_plan", {"operations": HANDOVER})], auto_approve=True)

    result = await graph.ainvoke(first_turn(), THREAD)

    assert "__interrupt__" not in result
    assert world.executed == ["p1"]


def test_as_dict_reads_adapter_blocks_plain_text_and_errors():
    assert as_dict(blocks({"ok": True})) == {"ok": True}
    assert as_dict('{"ok": true}') == {"ok": True}
    bad = as_dict([{"type": "text", "text": "Error executing tool propose_plan: boom"}])
    assert bad["error"] == "tool_error" and "boom" in bad["detail"]


async def test_invented_codes_are_rejected_before_any_tool_runs():
    world, llm, graph = start([
        call("propose_plan", {"operations": HANDOVER[:1]}),
        AIMessage("Which asset?"),
    ])

    await graph.ainvoke(first_turn("give a camera to Riya"), THREAD)

    assert world.plans == 0
    assert "unknown_code" in llm.seen[1][-1].content


OUT = {"op": "checkout", "asset_tag": BAD, "employee_code": "EMP001", "due_at": "2026-12-18T18:00:00"}
ALT = {"op": "checkout", "asset_tag": "CAM-001", "employee_code": "EMP001", "due_at": "2026-12-18T18:00:00"}
REQUEST = f"check out {BAD} to EMP001"
FREE = [{"asset_tag": "CAM-001", "name": "Sony A7 III", "category": "CAMERA", "status": "AVAILABLE"}]
SEARCH = {"category": "CAMERA", "status": "AVAILABLE"}


async def test_failed_dry_run_offers_alternatives_then_new_plan_needs_approval():
    world, llm, graph = start([
        call("propose_plan", {"operations": [OUT]}),
        call("search_assets", SEARCH, "c2"),
        AIMessage("That one is out. Free: CAM-001 (Sony A7 III). Which one?"),
        call("propose_plan", {"operations": [ALT]}, "c3"),
    ])
    world.free = FREE

    result = await graph.ainvoke(first_turn(REQUEST), THREAD)

    assert "not available" in llm.seen[1][-1].content  # model saw the real reason
    assert world.calls == ["propose_plan", "search_assets"]
    assert "__interrupt__" not in result and world.executed == []
    assert "CAM-001" in result["messages"][-1].content

    result = await graph.ainvoke(
        {"messages": [HumanMessage("the A7 III")], "steps": 0, "pending": None}, THREAD
    )

    assert result["__interrupt__"][0].value["plan_id"] == "p2"  # still behind the card
    assert world.executed == []
    await graph.ainvoke(Command(resume="yes"), THREAD)
    assert world.executed == ["p2"]


async def test_no_alternatives_is_said_plainly():
    world, _, graph = start([
        call("propose_plan", {"operations": [OUT]}),
        call("search_assets", SEARCH, "c2"),
        AIMessage("That one is out and no similar asset is free."),
    ])

    result = await graph.ainvoke(first_turn(REQUEST), THREAD)

    assert world.plans == 1 and world.executed == []
    assert "__interrupt__" not in result
    assert "no similar asset" in result["messages"][-1].content


async def test_model_that_reproposes_on_its_own_still_hits_the_gate():
    world, _, graph = start([
        call("propose_plan", {"operations": [OUT]}),
        call("search_assets", SEARCH, "c2"),
        call("propose_plan", {"operations": [ALT]}, "c3"),
    ])
    world.free = FREE

    result = await graph.ainvoke(first_turn(REQUEST), THREAD)

    assert result["__interrupt__"][0].value["plan_id"] == "p2"
    assert world.executed == []


async def test_graph_with_fewer_tools_still_plans_and_executes():
    world = World()
    keep = [t for t in world.tools() if t.name in {"resolve", "propose_plan", "execute_plan"}]
    llm = ScriptedLLM(replies=[call("overdue_report", {}), call("propose_plan", {"operations": HANDOVER}, "c2")])
    graph = build_graph(llm, keep, MemorySaver())

    result = await graph.ainvoke(first_turn(), THREAD)

    assert "overdue_report" not in world.calls
    assert result["__interrupt__"][0].value["plan_id"] == "p1"
    await graph.ainvoke(Command(resume="yes"), THREAD)
    assert world.executed == ["p1"]


def test_repair_codes():
    class Resolve:
        async def ainvoke(self, q):
            return json.dumps({"ok": True, "assets": {t: [{"asset_tag": "LAP-001"}] for t in q["assets"]}})

    said = [HumanMessage("lap1 is back")]
    good = {"operations": [{"asset_tag": "lap1"}]}
    assert asyncio.run(_repair_codes(good, said, Resolve())) == {"LAP-001"}
    assert good["operations"][0]["asset_tag"] == "LAP-001"
    invented = {"operations": [{"asset_tag": "LAP-009"}]}
    assert not asyncio.run(_repair_codes(invented, said, Resolve()))


def test_repair_skips_ambiguous_and_error_echo():
    class Two:
        async def ainvoke(self, q):
            hits = [{"asset_tag": "VEH-001"}, {"asset_tag": "VEH-002"}]
            return json.dumps({"ok": True, "assets": {t: hits for t in q["assets"]}})

    args = {"operations": [{"asset_tag": "van"}]}
    assert not asyncio.run(_repair_codes(args, [HumanMessage("take the van")], Two()))
    assert args["operations"][0]["asset_tag"] == "van"

    echo = ToolMessage('{"error": "unknown_code", "detail": "LAP-009"}', tool_call_id="x")
    assert _unknown_codes({"asset_tag": "LAP-009"}, [echo])
    


async def test_unknown_code_error_is_not_echoed_to_user():
    _, llm, graph = start([
        call("propose_plan", {"operations": HANDOVER[:1]}),
        AIMessage("I can't apply operation."),
        AIMessage("Which camera?"),
    ])

    result = await graph.ainvoke(first_turn("give a camera to Riya"), THREAD)

    assert result["messages"][-1].content == "Which camera?"
    assert "Do not answer yet" in llm.seen[2][-1].content
    
def test_ambiguous_codes():
    from langchain_core.messages import ToolMessage
    from ops_agent.agent.graph import _ambiguous_codes

    body = '{"ok": true, "assets": {"van": [{"asset_tag": "VEH-001"}, {"asset_tag": "VEH-002"}]}}'
    message = ToolMessage(content=body, name="resolve", tool_call_id="1")
    assert _ambiguous_codes([message]) == {"VEH-001", "VEH-002"}
    

def test_model_cannot_unblock_ambiguous_code():
    import json
    from langchain_core.messages import HumanMessage, ToolMessage
    from ops_agent.agent.graph import _ambiguous_codes

    def resolved(term, *tags):
        body = {"assets": {term: [{"asset_tag": t} for t in tags]}}
        return ToolMessage(json.dumps(body), tool_call_id=term, name="resolve")

    messages = [HumanMessage("give Priya any van"), resolved("van", "VEH-001", "VEH-002"),
                resolved("VEH-001", "VEH-001")]
    assert _ambiguous_codes(messages) == {"VEH-001", "VEH-002"}