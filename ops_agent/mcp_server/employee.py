from mcp.server.fastmcp import FastMCP

from ops_agent.mcp_server.tools_read import (
    load_checkouts,
    load_summary,
    register_asset_tools,
)


def build_server(client, employee_code):
    """Read-only. Identity is fixed by config, never a tool argument."""
    mcp = FastMCP("assetflow-employee")
    register_asset_tools(mcp, client)

    @mcp.tool()
    async def my_checkouts() -> dict:
        """Your own checkouts, current ones first."""
        return await load_checkouts(client, employee_code)

    @mcp.tool()
    async def my_summary() -> dict:
        """Your own checkout counts and average hold time."""
        return await load_summary(client, employee_code)

    return mcp


def main():
    from ops_agent.api_client import AssetFlowClient
    from ops_agent.settings import Env

    env = Env()
    if not env.assetflow_employee_code:
        raise SystemExit("ASSETFLOW_EMPLOYEE_CODE is not set")
    client = AssetFlowClient(
        env.assetflow_base_url,
        env.assetflow_employee_username,
        env.assetflow_employee_password,
    )
    build_server(client, env.assetflow_employee_code).run()  # stdio


if __name__ == "__main__":
    main()