"""Slack front-end. Run: python -m ops_agent.slack_bot.app"""
import asyncio
import html
import json
import logging
import re
import sys
import os
import yaml
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.memory import MemorySaver
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp
from datetime import datetime, timedelta, timezone
from ops_agent.agent.graph import build_graph
from ops_agent.agent.llm import get_llm
from ops_agent.api_client import AssetFlowClient
from ops_agent.settings import ROOT, Env, load_agent_config
from ops_agent.slack_bot.session import Session

log = logging.getLogger(__name__)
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

def error_line(exc):
    log.exception("request failed")
    if "429" in str(exc):
        wait = re.search(r"try again in ([\w.]+)", str(exc))
        return f"Rate limited by Groq. Retry in {wait.group(1) if wait else 'a while'}."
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


def build_app(token, session):
    app = AsyncApp(token=token)
    
    active = {}  # thread_id -> user who started it; only they can follow up untagged

    async def handle(event, client):
        channel, user = event["channel"], event.get("user")
        root = event.get("thread_ts") or event["ts"]

        async def reply(text, **extra):
            await client.chat_postMessage(channel=channel, thread_ts=root, text=text, **extra)

        if not session.can(user, "can_request"):
            return await reply("Not authorized.")
        text = html.unescape(re.sub(r"<@[^>]+>", "", event.get("text", ""))).strip()
        if not text:
            return
        await reply("Working on it")
        thread_id = f"{channel}:{root}"
        active.setdefault(thread_id, user)
        try:
            kind, out = await session.turn(thread_id, text, user)
        except Exception as exc:
            return await reply(error_line(exc))
        if kind == "pending":
            await reply("Proposed plan", blocks=plan_blocks(thread_id, out))
            approvers = [f"<@{u}>" for u in session.users
                         if session.can(u, "can_approve") and u != user]
            await reply(("Needs approval from " + " ".join(approvers)) if approvers
                        else "No other approver is configured. This plan cannot be approved.")
        else:
            await reply(out)

    @app.event("app_mention")
    async def on_mention(event, client):
        await handle(event, client)

    @app.event("message")
    async def on_message(event, client, context):
        if event.get("bot_id") or event.get("subtype"):
            return
        if event.get("channel_type") == "im":
            return await handle(event, client)
        thread = f"{event['channel']}:{event.get('thread_ts')}"
        tagged = f"<@{context.bot_user_id}>" in event.get("text", "")
        # a tagged message already arrives as app_mention, so skip it here
        if (event.get("thread_ts") and not tagged
                and active.get(thread) == event.get("user")):
            await handle(event, client)

    @app.action(re.compile("^plan_(approve|reject)$"))
    async def on_click(ack, body, action, client):
        await ack()  # Slack allows 3 seconds
        channel, card = body["channel"]["id"], body["message"]
        user, value = body["user"]["id"], json.loads(action["value"])
        root = card.get("thread_ts") or card["ts"]
        try:
            outcome, out = await session.decide(
                value["t"], value["p"], action["action_id"].removeprefix("plan_"), user
            )
        except Exception as exc:
            outcome, out = "error", error_line(exc)
        if outcome in LABELS:
            note = {"type": "context", "elements": [
                {"type": "mrkdwn", "text": f"{LABELS[outcome]} by <@{user}>"}]}
            await client.chat_update(
                channel=channel, ts=card["ts"], text=LABELS[outcome], blocks=[card["blocks"][0], note]
            )
        await client.chat_postMessage(channel=channel, thread_ts=root, text=out)

    return app


async def main():
    logging.basicConfig(level=logging.WARNING)
    env = Env()
    if not (env.slack_bot_token and env.slack_app_token):
        raise SystemExit("SLACK_BOT_TOKEN and SLACK_APP_TOKEN must be set in .env")
    config = {**load_agent_config(), "backend": "hosted", "role": "admin"}
    users = yaml.safe_load((ROOT / "config" / "slack_users.yaml").read_text(encoding="utf-8"))["users"]
    approver = AssetFlowClient(
        env.assetflow_base_url, env.assetflow_approver_username, env.assetflow_approver_password
    )
    mcp = MultiServerMCPClient(
        {"admin": {"command": sys.executable, "args": ["-m", "ops_agent.mcp_server.admin"],
                   "transport": "stdio", "cwd": str(ROOT), "env": dict(os.environ)}}
    )
    async with mcp.session("admin") as server:
        tools = await load_mcp_tools(server)
        print([t.name for t in tools])
        graph = build_graph(
            get_llm(config, env), tools, MemorySaver(),
            max_steps=config["max_steps"],
        )
        app = build_app(env.slack_bot_token, Session(graph, approver, users))
        await AsyncSocketModeHandler(app, env.slack_app_token).start_async()


if __name__ == "__main__":
    asyncio.run(main())