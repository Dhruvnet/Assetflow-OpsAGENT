import json
import logging
import re
import time
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, StateGraph
from langgraph.types import interrupt

from ops_agent.agent.state import AgentState

log = logging.getLogger(__name__)

HIDDEN_TOOL = "execute_plan"  # only this graph calls it, and only after approval
APPROVE = {"yes", "y", "approve"}
REJECT = {"no", "n", "cancel"}
LIMIT_REPLY = "I could not finish this within the step limit. Please rephrase or split the request."
GIVE_UP_REPLY = "I could not form a valid tool call for that. Please rephrase the request."
RETRY_NOTE = ("Do not answer yet. Call resolve with the names the user typed that you have not looked up, "
              "then call propose_plan with all operations.")
BAD_CALL_NOTE = "Your last tool call was malformed. Call the tool again with arguments that match its schema."
FEEDBACK_PREFIX = "The previous plan was not approved and is discarded. The user says: "
MANAGER_TOOLS = {"resolve", "search_assets", "get_asset", "employee_checkouts", "propose_plan", "execute_plan"}

def tool_text(content):
    """MCP adapter tools return a list of content blocks; the servers put JSON in the text."""
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content)


def as_dict(content):
    text = tool_text(content)
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        return data
    return {"ok": False, "error": "tool_error", "detail": text[:500]}


def _error_text(error, detail):
    return json.dumps({"ok": False, "error": error, "detail": detail})


def unknown_code_text(bad):
    return _error_text("unknown_code", f"Invalid codes: {', '.join(bad)}. Call resolve with the person or asset "
                       "name and use only the codes it returns. Then call propose_plan again.")


def _call_key(name, args):
    return (name, json.dumps(args, sort_keys=True))


def _earlier_calls(messages):
    """Keys of tool calls made since the user's last message, minus unknown_code rejections."""
    seen, rejected = set(), set()
    for message in reversed(messages[:-1]):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, ToolMessage) and '"unknown_code"' in tool_text(message.content):
            rejected.add(message.tool_call_id)
        elif isinstance(message, AIMessage):
            seen |= {_call_key(c["name"], c["args"]) for c in message.tool_calls if c["id"] not in rejected}
    return seen

CODE_KEYS = {"asset_tag", "employee_code"}


def _codes_in(args):
    if isinstance(args, dict):
        for key, value in args.items():
            if key in CODE_KEYS and isinstance(value, str):
                yield value
            else:
                yield from _codes_in(value)
    elif isinstance(args, list):
        for value in args:
            yield from _codes_in(value)


CODE_FORMAT = re.compile(r"[A-Z]{3}-\d{3}|EMP\d{3}")


def _unknown_codes(args, messages):
    """Codes that are malformed or never appeared in a user message or tool result."""
    texts = [tool_text(m.content) for m in messages if isinstance(m, (HumanMessage, ToolMessage))]
    # an unknown_code error repeats the bad code, so it must not count as "seen"
    seen_text = " ".join(t for t in texts if '"unknown_code"' not in t).upper()
    return [
        c for c in _codes_in(args)
        if not CODE_FORMAT.fullmatch(c.upper()) or not re.search(rf"\b{re.escape(c.upper())}\b", seen_text)
    ]


def _tokens(text):
    return [str(int(t)) if t.isdigit() else t for t in re.findall(r"[a-z]+|\d+", text.lower())]


def _user_said(term, messages):
    want = _tokens(term)
    said = [_tokens(tool_text(m.content)) for m in messages if isinstance(m, HumanMessage)]
    return bool(want) and any(t[i:i + len(want)] == want for t in said for i in range(len(t)))


async def _repair_codes(args, messages, resolve_tool):
    """Swap a term the user typed for the real code, if resolve finds exactly one match."""
    verified = set()
    if resolve_tool is None:
        return verified
    bad = set(_unknown_codes(args, messages))
    for op in args.get("operations") or []:
        for key, kind in (("asset_tag", "assets"), ("employee_code", "employees")):
            term = op.get(key) if isinstance(op, dict) else None
            if not isinstance(term, str) or term not in bad or not _user_said(term, messages):
                continue
            query = term.replace("-", " ").replace("_", " ")
            try:
                found = as_dict(await resolve_tool.ainvoke({"employees": [], "assets": [], kind: [query]}))
            except Exception:
                log.exception("could not repair code %s", term)
                continue
            hits = found.get(kind, {}).get(query, []) if found.get("ok") else []
            if len(hits) == 1:
                op[key] = hits[0][key]
                verified.add(op[key])
    return verified

def _ambiguous_codes(messages):
    """Codes that are only one of several matches for a term, since the user's last message.
    A single match clears a code only if the user typed that term."""
    many, single = set(), set()
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            break
        if isinstance(m, ToolMessage) and m.name == "resolve":
            found = as_dict(m.content)
            for kind, key in (("assets", "asset_tag"), ("employees", "employee_code")):
                for term, hits in found.get(kind, {}).items():
                    if len(hits) > 1:
                        many.update(h[key] for h in hits)
                    elif _user_said(term, messages):
                        single.update(h[key] for h in hits)
    return many - single

async def _call_model(model, messages, tool_names=()):
    """One model call, with a single repair attempt for a malformed tool call."""
    note = BAD_CALL_NOTE
    for attempt in (1, 2, 3):
        convo = messages if attempt == 1 else [*messages, HumanMessage(note)]
        try:
            reply = await model.ainvoke(convo)
        except Exception as exc:
            if "tool_use_failed" not in str(exc):  # Groq's code for a malformed call
                raise
            log.warning("attempt %d tool_use_failed: %s", attempt, str(exc)[:1500])
            note = (
                f"{BAD_CALL_NOTE} The only tools that exist, exact spelling: {', '.join(tool_names)}. "
                "Use one of these names. Do not invent others."
            )
            continue
        if reply.tool_calls or not reply.invalid_tool_calls:
            return reply
        log.warning(
            "attempt %d invalid_tool_calls: %s | content: %r",
            attempt, reply.invalid_tool_calls, str(reply.content)[:500],
        )
        note = f"{BAD_CALL_NOTE} Errors: {reply.invalid_tool_calls}"
    return AIMessage(GIVE_UP_REPLY)


async def _describe(resolve_tool, operations):
    """One readable line per operation, with names so the human can catch a wrong match."""
    employees, assets = {}, {}
    if resolve_tool is not None:
        try:
            found = as_dict(
                await resolve_tool.ainvoke(
                    {
                        "employees": sorted({o["employee_code"] for o in operations if o["op"] == "checkout"}),
                        "assets": sorted({o["asset_tag"] for o in operations}),
                    }
                )
            )
            if found.get("ok"):
                employees = {m["employee_code"]: m["full_name"] for ms in found["employees"].values() for m in ms}
                assets = {m["asset_tag"]: m["name"] for ms in found["assets"].values() for m in ms}
        except Exception:
            log.exception("could not look up names for the approval prompt")

    def label(code, names):
        return f"{code} ({names[code]})" if code in names else code

    lines = []
    for op in operations:
        asset = label(op["asset_tag"], assets)
        if op["op"] == "checkout":
            lines.append(f"CHECK OUT {asset} to {label(op['employee_code'], employees)}, due {op['due_at']}")
        else:
            maintenance = " -> MAINTENANCE" if op.get("needs_maintenance") else ""
            note = f": {op['condition_note']}" if op.get("condition_note") else ""
            lines.append(f"RETURN {asset}{maintenance}{note}")
    return lines


def _failure_reason(result):
    detail = result.get("detail", result)
    for item in detail.get("results", []) if isinstance(detail, dict) else []:
        if item["status"] not in ("rolled_back", "skipped"):
            return f"operation {item['index'] + 1} {item['status']}: {item.get('detail')}"
    return json.dumps(detail, default=str)[:400]


def build_graph(llm, tools, checkpointer, *, max_steps=8, auto_approve=False):
    visible = {t.name: t for t in tools}
    executor = visible.pop(HIDDEN_TOOL, None)
    model = llm.bind_tools(list(visible.values()))

    async def agent_node(state):
        steps = state.get("steps", 0)
        if steps >= max_steps:
            return {"messages": [AIMessage(LIMIT_REPLY)]}
        started = time.perf_counter()
        reply = await _call_model(model, state["messages"], list(visible))
        log.info("model call %d took %.1fs", steps + 1, time.perf_counter() - started)
        last = state["messages"][-1]
        if (not reply.tool_calls and "?" not in str(reply.content)
                and isinstance(last, ToolMessage) and '"unknown_code"' in tool_text(last.content)):
            reply = await _call_model(model, [*state["messages"], HumanMessage(RETRY_NOTE)], list(visible))
        if any(c["name"] == "resolve" for c in reply.tool_calls):
            # a plan made before the resolve result exists is a guess
            reply.tool_calls = [c for c in reply.tool_calls if c["name"] != "propose_plan"]
        return {"messages": [reply], "steps": steps + 1}

    async def tools_node(state):
        seen = _earlier_calls(state["messages"])
        results, pending = [], None
        ai, repaired = state["messages"][-1], False
        for call in state["messages"][-1].tool_calls:
            name, key = call["name"], _call_key(call["name"], call["args"])
            verified = set()
            if name == "propose_plan":
                verified = await _repair_codes(call["args"], state["messages"], visible.get("resolve"))
                repaired = repaired or bool(verified)
            if name not in visible:
                text = _error_text("unknown_tool", f"No tool named {name}.")
            elif key in seen:
                text = _error_text("repeated_call", "Identical call already made this turn. Use its earlier result.")
            elif name != "resolve" and (bad := [c for c in _unknown_codes(call["args"], state["messages"]) if c not in verified]):
                text = unknown_code_text(bad)
            elif name == "propose_plan" and (amb := [c for c in _codes_in(call["args"])
                                                     if c in _ambiguous_codes(state["messages"])]):
                text = _error_text("ambiguous", f"{', '.join(amb)} is one of several matches. Ask the user which one.")
            elif name == "propose_plan" and pending:
                text = _error_text("one_plan_at_a_time", "A plan is already waiting for approval.")
            else:
                started = time.perf_counter()
                try:
                    text = tool_text(await visible[name].ainvoke(call["args"]))
                    log.info("tool %s took %.1fs", name, time.perf_counter() - started)
                except Exception as exc:
                    log.exception("tool %s failed", name)
                    text = _error_text("tool_failed", str(exc)[:300])
                reply = as_dict(text) if name == "propose_plan" else {}
                if reply.get("status") == "PROPOSED":
                    operations = call["args"]["operations"]
                    pending = {
                        "plan_id": reply["plan_id"],
                        "expires_at": reply.get("expires_at"),
                        "lines": await _describe(visible.get("resolve"), operations),
                    }
            seen.add(key)
            results.append(ToolMessage(content=text, tool_call_id=call["id"], name=name))
        return {"messages": [ai, *results] if repaired else results, "pending": pending}

    async def confirm_node(state):
        pending = state["pending"]
        if auto_approve:
            answer = "yes"
        else:
            answer = interrupt(pending)  # the human sees the dry-run and answers
        verdict = str(answer).strip()
        if verdict.lower() in APPROVE:
            return await _execute(pending)
        if verdict.lower() in REJECT:
            return {"messages": [AIMessage("Cancelled. Nothing was changed.")], "pending": None}
        feedback = FEEDBACK_PREFIX + verdict
        return {"messages": [HumanMessage(feedback)], "pending": None, "steps": 0}

    async def _execute(pending):
        log.info("executing plan %s", pending["plan_id"])
        result = as_dict(await executor.ainvoke({"plan_id": pending["plan_id"]}))
        if result.get("ok") and result.get("status") == "EXECUTED":
            text = "Done. Applied:\n" + "\n".join(f"- {line}" for line in pending["lines"])
        else:
            text = f"Nothing was changed. Execution failed: {_failure_reason(result)}"
        return {"messages": [AIMessage(text)], "pending": None}

    def after_agent(state):
        return "tools" if state["messages"][-1].tool_calls else END

    def after_tools(state):
        return "confirm" if state.get("pending") else "agent"

    def after_confirm(state):
        return "agent" if isinstance(state["messages"][-1], HumanMessage) else END

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tools_node)
    graph.add_node("confirm", confirm_node)
    graph.set_entry_point("agent")
    graph.add_conditional_edges("agent", after_agent, {"tools": "tools", END: END})
    graph.add_conditional_edges("tools", after_tools, {"confirm": "confirm", "agent": "agent"})
    graph.add_conditional_edges("confirm", after_confirm, {"agent": "agent", END: END})
    return graph.compile(checkpointer=checkpointer)