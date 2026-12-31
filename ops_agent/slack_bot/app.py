"""Slack front-end. Run: python -m ops_agent.slack_bot.app"""
import asyncio
import html
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.memory import MemorySaver
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from ops_agent.agent.graph import MANAGER_TOOLS, as_dict, build_graph
from ops_agent.agent.llm import get_llm
from ops_agent.api_client import AssetFlowClient
from ops_agent.settings import ROOT, Env, load_agent_config
from ops_agent.slack_bot.nudge import format_report, seconds_until
from ops_agent.slack_bot.session import Session

log = logging.getLogger("ops_agent.slack_bot.app")
LABELS = {"approved": "Approved", "rejected": "Rejected", "failed": "Not approved, clicked"}
LOCAL = timezone(timedelta(hours=5, minutes=30))  # IST, hardcoded
ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?")


def pretty(ts):
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return ts
    if d.tzinfo:  # timezone-aware (expiry): convert. Naive (due date): show as given.
        d = d.astimezone(LOCAL)
    return d.strftime("%a %d %b %Y, %H:%M")


ROW = re.compile(r"- (?:asset name|asset tag|employee code): ")
FIELD = re.compile(r", (?=[a-z]+(?: [a-z]+)*: )")

def _list_lines(rows):
    statuses = {r.get("status") for r in rows}
    shared = statuses.pop() if len(statuses) == 1 else None
    head = f"*{len(rows)} found*" + (f" (all {shared.replace('_', ' ').lower()})" if shared else "")
    lines = [head]
    for row in rows:
        code = row.pop("asset tag", None) or row.pop(next(iter(row)))
        name = row.pop("name", None) or row.pop("asset name", None) or row.pop("full name", None)
        parts = [name] if name else []
        dates = []
        if shared:
            row.pop("status", None)
        if row.pop("is active", None) == "False":
            parts.append("inactive")
        for key, value in row.items():
            if key in ("category", "status"):
                parts.append(value.replace("_", " ").capitalize())
            elif key in ("checked out at", "due at"):
                dates.append(f"{key.removesuffix(' at')} {value}")
            else:
                parts.append(f"{key} {value}")
        line = f"• `{code}`  " + " · ".join(parts)
        if dates:
            line += "\n      " + " · ".join(dates)
        lines.append(line)
    return lines


def present(text):
    """Slack display only. The graph's text stays unchanged for tests and history."""
    text = html.escape(text, quote=False)  # names and notes cannot inject Slack markup
    text = ISO.sub(lambda m: pretty(m.group()), text)
    text = re.sub(r"^I can't apply operation \d+: ", "❌ *Not done:* ", text)
    text = re.sub(r"^Done\. Applied:", "✅ *Done*", text)
    out, rows = [], []
    for line in text.split("\n"):
        if ROW.match(line):
            rows.append(dict(f.split(": ", 1) for f in FIELD.split(line[2:])))
            continue
        if rows:
            out += _list_lines(rows)
            rows = []
        out.append(line)
    if rows:
        out += _list_lines(rows)
    return "\n".join(out)

def error_line(exc):
    log.exception("request failed")
    if "429" in str(exc):
        wait = re.search(r"try again in ([\w.]+)", str(exc))
        return f"Rate limited by the model server. Retry in {wait.group(1) if wait else 'a while'}."
    return f"Error: {type(exc).__name__}. Check the data before retrying; details are in the bot console."


def plan_blocks(thread_id, plan):
    lines = [ISO.sub(lambda m: pretty(m.group()), ln) for ln in plan["lines"]]
    text = "\n".join(["Proposed plan (nothing has changed yet):", *lines,
                      f"Expires: {pretty(plan['expires_at'])} IST", "To change it, reply in this thread."])
    value = json.dumps({"t": thread_id, "p": plan["plan_id"]})
    buttons = [
        {"type": "button", "action_id": f"plan_{v}", "style": style, "value": value,
         "text": {"type": "plain_text", "text": v.title()}}
        for v, style in (("approve", "primary"), ("reject", "danger"))
    ]
    # plain_text: names and notes cannot inject Slack markup
    return [{"type": "section", "text": {"type": "plain_text", "text": text[:3000]}},
            {"type": "actions", "elements": buttons}]


async def report_loop(client, fetch, channel, hour):
    # shortcut: a run is missed if the bot is down or the host asleep at that hour
    while True:
        await asyncio.sleep(seconds_until(datetime.now(LOCAL), hour))
        try:
            text = format_report(await fetch(), datetime.now(LOCAL).strftime("%a %d %b %Y"))
            if text:
                await client.chat_postMessage(channel=channel, text=text)
        except Exception:
            log.exception("overdue report failed")
        await asyncio.sleep(60)  # never fire twice in the same minute


def build_app(token, sessions, users, load_users):
    app = AsyncApp(token=token)

    active = {}  # thread_id -> user who started it; only they can follow up untagged
    owner = {}  # thread_id -> role whose tools the thread uses

    def role_of(user):
        rights = users.get(user) or {}
        return rights.get("role", "manager") if rights.get("can_request") else None

    async def handle(event, client, bot_id):
        channel, user = event["channel"], event.get("user")
        root = event.get("thread_ts") or event["ts"]

        async def reply(text, **extra):
            await client.chat_postMessage(channel=channel, thread_ts=root, text=text, **extra)

        await load_users()
        role = role_of(user)
        if role is None:
            return await reply("Not authorized.")
        text = html.unescape(event.get("text", "").replace(f"<@{bot_id}>", "")).strip()
        if not text:
            return
        thread_id = f"{channel}:{root}"
        if owner.setdefault(thread_id, role) != role:
            return await reply("This thread runs with different permissions. Start a new thread.")
        await reply("Working on it")
        active.setdefault(thread_id, user)
        try:
            kind, out = await sessions[role].turn(thread_id, text)
        except Exception as exc:
            return await reply(error_line(exc))
        if kind == "pending":
            log.info("plan %s requested by slack:%s", out["plan_id"], user)
            await reply("Proposed plan", blocks=plan_blocks(thread_id, out))
        else:
            await reply(present(out))   

    @app.event("app_mention")
    async def on_mention(event, client, context):
        await handle(event, client, context.bot_user_id)

    @app.event("message")
    async def on_message(event, client, context):
        if event.get("bot_id") or event.get("subtype"):
            return
        if event.get("channel_type") == "im":
            return await handle(event, client, context.bot_user_id)
        thread = f"{event['channel']}:{event.get('thread_ts')}"
        tagged = f"<@{context.bot_user_id}>" in event.get("text", "")
        # a tagged message already arrives as app_mention, so skip it here
        if (event.get("thread_ts") and not tagged
                and active.get(thread) == event.get("user")):
            await handle(event, client, context.bot_user_id)

    @app.action(re.compile("^plan_(approve|reject)$"))
    async def on_click(ack, body, action, client):
        await ack()  # Slack allows 3 seconds
        await load_users()
        channel, card = body["channel"]["id"], body["message"]
        user, value = body["user"]["id"], json.loads(action["value"])
        root = card.get("thread_ts") or card["ts"]
        try:
            outcome, out = await sessions[owner.get(value["t"], "manager")].decide(
                value["t"], value["p"], action["action_id"].removeprefix("plan_"), user
            )
        except Exception as exc:
            outcome, out = "error", error_line(exc)
        log.info("plan %s click by slack:%s: %s", value["p"], user, outcome)
        if outcome in LABELS:
            note = {"type": "context", "elements": [
                {"type": "mrkdwn", "text": f"{LABELS[outcome]} by <@{user}>"}]}
            await client.chat_update(
                channel=channel, ts=card["ts"], text=LABELS[outcome], blocks=[card["blocks"][0], note]
            )
        await client.chat_postMessage(channel=channel, thread_ts=root, text=present(out))

    return app


async def main():
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("ops_agent").setLevel(logging.INFO)  # shows timings from graph.py
    env = Env()
    if not (env.slack_bot_token and env.slack_app_token):
        raise SystemExit("SLACK_BOT_TOKEN and SLACK_APP_TOKEN must be set in .env")
    config = {**load_agent_config(), "role": "admin"}  # bot only starts the admin MCP server
    users = {}  # filled from the API before every message and click
    approver = AssetFlowClient(
        env.assetflow_base_url, env.assetflow_approver_username, env.assetflow_approver_password
    )

    async def load_users():
        res = await approver.get("slack-users/")
        users.clear()  # API down means nobody is authorized
        if res["ok"]:
            users.update(res["data"]["users"])
        else:
            log.warning("could not load Slack users: %s %s", res["status"], res["error"])

    mcp = MultiServerMCPClient(
        {"admin": {"command": sys.executable, "args": ["-m", "ops_agent.mcp_server.admin"],
                   "transport": "stdio", "cwd": str(ROOT), "env": dict(os.environ)}}
    )
    async with mcp.session("admin") as server:
        tools = await load_mcp_tools(server)
        print([t.name for t in tools])
        llm = get_llm(config, env)
        sessions = {
            role: Session(build_graph(llm, role_tools, MemorySaver(), max_steps=config["max_steps"]), approver, users)
            for role, role_tools in (
                ("administrator", tools),
                ("manager", [t for t in tools if t.name in MANAGER_TOOLS]),
            )
        }
        app = build_app(env.slack_bot_token, sessions, users, load_users)
        if config.get("report_channel"):
            overdue = next(t for t in tools if t.name == "overdue_report")

            async def fetch():
                return as_dict(await overdue.ainvoke({}))

            report_task = asyncio.create_task(  # noqa: F841 keep a reference
                report_loop(app.client, fetch, config["report_channel"], config.get("report_hour", 10))
            )
        await AsyncSocketModeHandler(app, env.slack_app_token).start_async()


if __name__ == "__main__":
    asyncio.run(main())