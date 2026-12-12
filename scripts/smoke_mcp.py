"""List a server's tools and call one read tool over real stdio. Usage: python scripts/smoke_mcp.py admin|employee"""
import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROLES = {"admin": "overdue_report", "employee": "my_checkouts"}


async def main(role):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", f"ops_agent.mcp_server.{role}"]
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(sorted(tool.name for tool in (await session.list_tools()).tools))
            result = await session.call_tool(ROLES[role], {})
            print(result.content[0].text[:400])


asyncio.run(main(sys.argv[1]))