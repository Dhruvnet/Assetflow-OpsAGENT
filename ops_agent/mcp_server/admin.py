from typing import Annotated
from uuid import UUID

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from ops_agent.mcp_server.schemas import MAX_OPERATIONS, Operation
from ops_agent.mcp_server.tools_plan import dry_run_plan, run_plan
from ops_agent.mcp_server.tools_read import (
    load_checkouts,
    load_employees,
    load_overdue,
    load_summary,
    register_asset_tools,
    resolve_names,
)


def build_server(client):
    mcp = FastMCP("assetflow-admin")
    register_asset_tools(mcp, client)

    @mcp.tool()
    async def resolve(employees: list[str], assets: list[str]) -> dict:
        """Find employees and assets from names, partial names or codes.

        Returns up to 5 candidates per query. Several candidates means the
        request is ambiguous: ask the user which one.
        """
        return await resolve_names(client, employees, assets)

    @mcp.tool()
    async def employee_summary(employee_code: str) -> dict:
        """Checkout counts and average hold time for one employee."""
        return await load_summary(client, employee_code)

    @mcp.tool()
    async def employee_checkouts(employee_code: str) -> dict:
        """An employee's checkouts, current ones first."""
        return await load_checkouts(client, employee_code)
    
    @mcp.tool()
    async def list_employees(active_only: bool = True) -> dict:
        """List employees (first 20 and the total), active ones by default. For questions about everyone."""
        return await load_employees(client, active_only)
    
    @mcp.tool()
    async def overdue_report() -> dict:
        """All checkouts that are past their due date."""
        return await load_overdue(client)

    @mcp.tool()
    async def propose_plan(
        operations: Annotated[
            list[Operation], Field(min_length=1, max_length=MAX_OPERATIONS)
        ],
    ) -> dict:
        """Dry-run 1 to 6 operations. Changes nothing.

        Returns plan_id and one result per operation. Only a plan whose status
        is PROPOSED can go ahead. Use tags and codes from resolve; never invent them.
        """
        return await dry_run_plan(client, [op.model_dump() for op in operations])

    @mcp.tool()
    async def execute_plan(plan_id: UUID) -> dict:
        """Apply a plan that a different user has approved. Returns a conflict if it is not approved. The application calls this after approval; the model never does."""
        return await run_plan(client, str(plan_id))

    return mcp


def main():
    from ops_agent.api_client import AssetFlowClient
    from ops_agent.settings import Env

    env = Env()
    client = AssetFlowClient(
        env.assetflow_base_url, env.assetflow_username, env.assetflow_password
    )
    build_server(client).run()  # stdio


if __name__ == "__main__":
    main()