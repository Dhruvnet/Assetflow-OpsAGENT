import asyncio

import pytest
from langchain_core.messages import AIMessage

from ops_agent.slack_bot.session import Session
from ops_agent.tests.test_graph import CODES, HANDOVER, call, start

pytestmark = pytest.mark.anyio

USERS = {
    "U1": {"can_request": True, "can_approve": True},
    "U2": {"can_request": True},
    "U3": {"can_request": True, "can_approve": True},
}

class FakeApprover:
    def __init__(self):
        self.posts = []

    async def post(self, path, json=None, *, retry=False):
        self.posts.append((path, json))
        return {"ok": True}


async def proposed(*more, user=None):
    world, _, graph = start([call("propose_plan", {"operations": HANDOVER}), *more])
    session = Session(graph, FakeApprover(), USERS)
    kind, plan = await session.turn("t", f"handover: {CODES}", user)
    assert kind == "pending"
    return world, session, plan["plan_id"]


async def test_approve_executes():
    world, session, plan_id = await proposed()

    outcome, text = await session.decide("t", plan_id, "approve", "U1")

    assert outcome == "approved" and text.startswith("Done.")
    assert world.executed == [plan_id]
    assert session.approver.posts == [(f"plans/{plan_id}/approve/", {"approval_ref": "slack:U1"})]


async def test_reject_cancels():
    world, session, plan_id = await proposed()

    outcome, text = await session.decide("t", plan_id, "reject", "U1")

    assert outcome == "rejected" and text.startswith("Cancelled")
    assert world.executed == []


async def test_non_approver_is_refused():
    world, session, plan_id = await proposed()

    assert (await session.decide("t", plan_id, "approve", "U2"))[0] == "denied"
    assert world.executed == [] and session.approver.posts == []


async def test_typed_yes_does_not_execute():
    world, session, _ = await proposed()

    await session.turn("t", "yes")

    assert world.executed == [] and session.approver.posts == []


async def test_double_click_runs_once():
    world, session, plan_id = await proposed()

    results = await asyncio.gather(*(session.decide("t", plan_id, "approve", "U1") for _ in range(2)))

    assert sorted(r[0] for r in results) == ["approved", "stale"]
    assert world.executed == [plan_id]


async def test_old_card_cannot_approve_revised_plan():
    world, session, old = await proposed(call("propose_plan", {"operations": HANDOVER[:1]}, "c2"))
    await session.turn("t", "only the return")

    assert (await session.decide("t", old, "approve", "U1"))[0] == "stale"
    assert world.executed == [] and session.approver.posts == []


async def test_follow_up_message_keeps_history():
    _, _, graph = start([AIMessage("Which one?"), AIMessage("ok")])
    session = Session(graph, FakeApprover(), USERS)

    await session.turn("t", "a camera")
    assert await session.turn("t", "CAM-001") == ("final", "ok")
    


async def test_requester_cannot_approve_own_plan():
    world, session, plan_id = await proposed(user="U1")

    assert (await session.decide("t", plan_id, "approve", "U1"))[0] == "denied"
    assert world.executed == [] and session.approver.posts == []
    assert "t" in session.pending  # card still live for another admin


async def test_other_admin_approves_and_requester_is_sent():
    world, session, plan_id = await proposed(user="U1")

    outcome, _ = await session.decide("t", plan_id, "approve", "U3")

    assert outcome == "approved" and world.executed == [plan_id]
    assert session.approver.posts == [
        (f"plans/{plan_id}/approve/",
         {"approval_ref": "slack:U3", "requested_by_ref": "slack:U1"})
    ]


async def test_requester_can_cancel_own_plan_without_can_approve():
    world, session, plan_id = await proposed(user="U2")

    outcome, text = await session.decide("t", plan_id, "reject", "U2")

    assert outcome == "rejected" and text.startswith("Cancelled")
    assert world.executed == []


async def test_other_user_cannot_write_into_thread():
    world, session, plan_id = await proposed(user="U1")

    kind, text = await session.turn("t", "make it cheaper", "U3")

    assert kind == "final" and text.startswith("Only the person")
    assert session.pending["t"]["plan_id"] == plan_id