import pytest

from ops_agent.mcp_server import admin, employee
from ops_agent.mcp_server.tools_plan import dry_run_plan, run_plan
from ops_agent.mcp_server.tools_read import (
    load_asset,
    load_checkouts,
    load_employees,
    load_summary,
    resolve_names,
)
from ops_agent.approval import approve
pytestmark = pytest.mark.anyio


class FakeClient:
    """Canned AssetFlowClient. routes: (method, path) -> result, or a callable(params/json)."""

    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    async def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        route = self.routes[("GET", path)]
        return route(params) if callable(route) else route

    async def post(self, path, json=None, *, retry=False):
        self.calls.append(("POST", path, json, retry))
        route = self.routes[("POST", path)]
        return route(json) if callable(route) else route


def ok(data):
    return {"ok": True, "status": 200, "data": data}


def fail(status, error, detail):
    return {"ok": False, "status": status, "error": error, "detail": detail}


def page(rows):
    return ok({"count": len(rows), "next": None, "results": rows})


SONY = {"id": 7, "asset_tag": "CAM-001", "name": "Sony A7 III", "category": "CAMERA",
        "status": "AVAILABLE", "purchase_date": "2026-06-01"}
SONY_SEEN = {"asset_tag": "CAM-001", "name": "Sony A7 III", "category": "CAMERA", "status": "AVAILABLE"}


def riya(code, surname):
    return {"employee_code": code, "full_name": f"Riya {surname}", "is_active": True}


# ---- read tools ----------------------------------------------------


async def test_resolve_returns_trimmed_candidates_per_query():
    client = FakeClient({
        ("GET", "employees/"): lambda p: page([riya("EMP001", "Sharma"), riya("EMP007", "Desai")]),
        ("GET", "assets/"): lambda p: page([SONY]),
    })

    out = await resolve_names(client, ["Riya"], ["Sony A7"])

    assert out == {
        "ok": True,
        "employees": {"Riya": [riya("EMP001", "Sharma"), riya("EMP007", "Desai")]},
        "assets": {"Sony A7": [SONY_SEEN]},
    }


async def test_resolve_caps_candidates_at_five():
    rows = [riya(f"EMP{i:03d}", "X") for i in range(8)]
    client = FakeClient({("GET", "employees/"): lambda p: page(rows)})

    out = await resolve_names(client, ["Riya"], [])

    assert len(out["employees"]["Riya"]) == 5


async def test_resolve_falls_back_to_words_when_phrase_matches_nothing():
    client = FakeClient({
        ("GET", "assets/"): lambda p: page([SONY] if p["search"] == "Sony" else []),
    })

    out = await resolve_names(client, [], ["the Sony"])

    assert [call[2]["search"] for call in client.calls] == ["the Sony", "the", "Sony"]
    assert out["assets"]["the Sony"] == [SONY_SEEN]


async def test_resolve_skips_blank_query():
    client = FakeClient()

    out = await resolve_names(client, ["  "], [])

    assert client.calls == []
    assert out["employees"] == {"  ": []}


async def test_get_asset_looks_up_id_from_tag_then_fetches_detail():
    detail = {**SONY, "status": "CHECKED_OUT", "created_at": "x", "updated_at": "y",
              "current_holder": {"employee_code": "EMP001", "full_name": "Riya Sharma"}}
    client = FakeClient({
        ("GET", "assets/"): lambda p: page([SONY]),
        ("GET", "assets/7/"): ok(detail),
    })

    out = await load_asset(client, "CAM-001")

    assert client.calls[0][2] == {"asset_tag": "CAM-001"}
    assert out == {
        "ok": True, "asset_tag": "CAM-001", "name": "Sony A7 III", "category": "CAMERA",
        "status": "CHECKED_OUT", "purchase_date": "2026-06-01",
        "current_holder": {"employee_code": "EMP001", "full_name": "Riya Sharma"},
    }


async def test_get_asset_unknown_tag_is_not_found():
    client = FakeClient({("GET", "assets/"): lambda p: page([])})

    out = await load_asset(client, "NOPE-1")

    assert out["ok"] is False and out["error"] == "not_found"


async def test_checkouts_put_held_first_drop_ids_and_cap():
    returned = {"id": 1, "asset_tag": "OLD", "status": "RETURNED"}
    held = {"id": 2, "asset_tag": "CAM-003", "status": "HELD"}
    client = FakeClient({
        ("GET", "employees/EMP001/checkouts/"): ok(
            {"employee_code": "EMP001", "checkouts": [returned] * 24 + [held]}
        ),
    })

    out = await load_checkouts(client, "EMP001")

    assert out["total"] == 25 and len(out["checkouts"]) == 20
    assert out["checkouts"][0] == {"asset_tag": "CAM-003", "status": "HELD"}
    assert all("id" not in row for row in out["checkouts"])


async def test_path_values_are_quoted():
    client = FakeClient({("GET", "employees/EMP001%2F..%2Fx/summary/"): ok({"employee_code": "x"})})

    await load_summary(client, "EMP001/../x")  # KeyError if the slash were not quoted

async def test_list_employees_hides_inactive_and_reports_total():
    gone = {**riya("EMP009", "Gone"), "is_active": False}
    client = FakeClient({("GET", "employees/"): lambda p: page([riya("EMP001", "Sharma"), gone])})

    out = await load_employees(client)

    assert [e["employee_code"] for e in out["employees"]] == ["EMP001"]
    assert out["total"] == 2  # the API's count, which may include inactive staff
    
# ---- plan tools ----------------------------------------------------


async def test_dry_run_posts_operations_once_without_retry():
    ops = [{"op": "return", "asset_tag": "CAM-003", "condition_note": "", "needs_maintenance": True}]
    client = FakeClient({
        ("POST", "plans/"): ok({"plan_id": "p1", "status": "PROPOSED", "expires_at": "t",
                                "results": [{"index": 0, "status": "ok"}]}),
    })

    out = await dry_run_plan(client, ops)

    assert client.calls == [("POST", "plans/", {"operations": ops}, False)]
    assert out["ok"] and out["plan_id"] == "p1"


async def test_run_plan_retries_and_passes_failure_body_through():
    body = {"plan_id": "p1", "status": "FAILED",
            "results": [{"index": 0, "status": "rolled_back"}, {"index": 1, "status": "conflict"}]}
    client = FakeClient({("POST", "plans/p1/execute/"): fail(409, "conflict", body)})

    out = await run_plan(client, "p1")

    assert client.calls[0][3] is True
    assert out["error"] == "conflict" and out["detail"] == body


# ---- servers -------------------------------------------------------


async def test_admin_server_tools_and_operation_limit():
    tools = await admin.build_server(FakeClient()).list_tools()

    assert {t.name for t in tools} == {
        "resolve", "search_assets", "get_asset", "employee_summary",
        "employee_checkouts", "overdue_report", "propose_plan", "execute_plan",
        "list_employees",
    }
    schema = next(t for t in tools if t.name == "propose_plan").inputSchema
    assert schema["properties"]["operations"]["maxItems"] == 6


async def test_employee_server_has_four_read_tools_and_no_identity_argument():
    tools = await employee.build_server(FakeClient(), "EMP001").list_tools()

    assert {t.name for t in tools} == {"search_assets", "get_asset", "my_checkouts", "my_summary"}
    for tool in tools:
        if tool.name.startswith("my_"):
            assert tool.inputSchema.get("properties", {}) == {}


async def test_my_checkouts_uses_the_configured_code():
    client = FakeClient({
        ("GET", "employees/EMP001/checkouts/"): ok({"employee_code": "EMP001", "checkouts": []}),
    })

    await employee.build_server(client, "EMP001").call_tool("my_checkouts", {})

    assert client.calls[0][1] == "employees/EMP001/checkouts/"
    

async def test_approve_posts_ref_with_retry():
    client = FakeClient({("POST", "plans/p1/approve/"): ok({"plan_id": "p1"})})

    await approve(client, "p1", "cli:local")

    assert client.calls == [("POST", "plans/p1/approve/", {"approval_ref": "cli:local"}, True)]