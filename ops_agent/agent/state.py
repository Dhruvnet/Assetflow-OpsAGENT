from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    steps: int  # model calls so far in this user turn
    pending: dict | None  # proposed plan waiting for the human: plan_id, expires_at, lines