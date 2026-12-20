"""One Slack thread = one graph thread. No Slack imports here."""
import asyncio
from collections import defaultdict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import Command

from ops_agent.agent.graph import APPROVE, REJECT
from ops_agent.agent.prompts import system_prompt
from ops_agent.approval import approve
import logging

log = logging.getLogger(__name__)

class Session:
    def __init__(self, graph, approver, users):
        self.graph, self.approver, self.users = graph, approver, users
        self.requesters = {}  # thread_id -> slack user id that started it
        self.pending = {}  # thread_id -> plan waiting for a button click
        self.locks = defaultdict(asyncio.Lock)

    def can(self, user_id, right):
        return bool(self.users.get(user_id, {}).get(right))

    async def turn(self, thread_id, text, user_id=None):
        """Returns ("pending", plan) or ("final", text)."""
        config = {"configurable": {"thread_id": thread_id}}
        async with self.locks[thread_id]:
            owner = self.requesters.setdefault(thread_id, user_id)
            if user_id != owner:
                return "final", "Only the person who started this thread can change it. Start a new request."
            if thread_id in self.pending:
                if text.strip().lower() in APPROVE | REJECT:  # only buttons decide
                    return "final", "Use the Approve or Reject button on the plan card."
                # popped first: if the model call fails, the old plan stays dead
                del self.pending[thread_id]
                payload = Command(resume=text)
            else:
                messages = [HumanMessage(text)]
                state = await self.graph.aget_state(config)
                if not state.values.get("messages"):
                    messages.insert(0, SystemMessage(system_prompt()))
                payload = {"messages": messages, "steps": 0, "pending": None}
            result = await self.graph.ainvoke(payload, config)
            if "__interrupt__" in result:
                self.pending[thread_id] = result["__interrupt__"][0].value
                return "pending", self.pending[thread_id]
            return "final", result["messages"][-1].content

    async def decide(self, thread_id, plan_id, verdict, user_id):
        """verdict: "approve" or "reject". Returns (outcome, text)."""
        requester = self.requesters.get(thread_id)
        # the requester may always cancel their own plan
        if not (verdict == "reject" and user_id == requester) and not self.can(user_id, "can_approve"):
            return "denied", "You are not allowed to approve or reject plans."
        config = {"configurable": {"thread_id": thread_id}}
        async with self.locks[thread_id]:
            plan = self.pending.get(thread_id)
            # an old card must never approve a newer plan
            if not plan or plan["plan_id"] != plan_id:
                return "stale", "That plan is no longer pending."
            if verdict == "approve" and user_id == requester:
                return "denied", "You cannot approve your own request. Ask another admin."
            outcome, answer, reason = "rejected", "no", None
            if verdict == "approve":
                res = await approve(
                    self.approver, plan_id, f"slack:{user_id}",
                    f"slack:{requester}" if requester else "",
                )
                if res["ok"]:
                    outcome, answer = "approved", "yes"
                else:
                    outcome = "failed"
                    reason = f"Not approved by server: {str(res.get('detail'))[:200]}. Ask again."
            del self.pending[thread_id]
            result = await self.graph.ainvoke(Command(resume=answer), config)
            return outcome, reason or result["messages"][-1].content
        
        