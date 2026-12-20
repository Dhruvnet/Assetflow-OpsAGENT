import re
from urllib.parse import quote

from ops_agent.mcp_server.schemas import (
    ASSET_FIELDS,
    EMPLOYEE_FIELDS,
    AssetCategory,
    AssetStatus,
    pick,
)

MAX_CANDIDATES = 5
MAX_LISTED = 20
MIN_WORD_LEN = 3


def _seg(value):
    """Make a value safe as a single URL path segment."""
    return quote(value, safe="")

TAG_LIKE = re.compile(r"^([A-Za-z]{3})[\s_-]*0*(\d{1,3})$")


def _tag_variant(query, key):
    """'cam1', 'cam 1', 'cam-001' -> 'CAM-001'; 'emp6' -> 'EMP006'. None if not tag-like."""
    match = TAG_LIKE.match(query)
    if not match:
        return None
    prefix, number = match.group(1).upper(), int(match.group(2))
    return f"{prefix}-{number:03d}" if key == "asset_tag" else f"{prefix}{number:03d}"


async def _find(client, path, query, fields, key):
    """Candidates for one query. Tag-like text is normalized first; if the whole phrase
    matches nothing, try its words.

    shortcut: word-split fallback, swap for server-side ranking if recall is poor.
    """
    query = query.strip()
    if not query:
        return {"ok": True, "matches": []}
    words = [w for w in query.split() if len(w) >= MIN_WORD_LEN]
    variant = _tag_variant(query, key)
    terms = [*([variant] if variant else []), query, *(words if len(words) > 1 else [])]
    rows = {}
    for term in terms:
        result = await client.get(path, params={"search": term})
        if not result["ok"]:
            return result
        for row in result["data"]["results"]:
            rows.setdefault(row[key], pick(row, fields))
        if rows:
            break
    return {"matches": list(rows.values())[:MAX_CANDIDATES], "ok": True}

async def resolve_names(client, employees, assets):
    out = {"ok": True, "employees": {}, "assets": {}}
    for bucket, path, fields, key, queries in (
        ("employees", "employees/", EMPLOYEE_FIELDS, "employee_code", employees),
        ("assets", "assets/", ASSET_FIELDS, "asset_tag", assets),
    ):
        for query in queries:
            result = await _find(client, path, query, fields, key)
            if not result["ok"]:
                return result
            out[bucket][query] = result["matches"]
    return out


async def query_assets(client, query=None, status=None, category=None):
    params = {
        name: value
        for name, value in (("search", query), ("status", status), ("category", category))
        if value
    }
    result = await client.get("assets/", params=params)
    if not result["ok"]:
        return result
    data = result["data"]
    return {
        "ok": True,
        "total": data["count"],
        "assets": [pick(row, ASSET_FIELDS) for row in data["results"]],
    }


async def load_asset(client, asset_tag):
    # The detail endpoint is keyed by numeric id, so find the id from the exact tag first.
    found = await client.get("assets/", params={"asset_tag": asset_tag})
    if not found["ok"]:
        return found
    rows = found["data"]["results"]
    if not rows:
        return {
            "ok": False,
            "status": 404,
            "error": "not_found",
            "detail": {"asset_tag": "Asset does not exist."},
        }
    detail = await client.get(f"assets/{rows[0]['id']}/")
    if not detail["ok"]:
        return detail
    fields = (*ASSET_FIELDS, "purchase_date", "current_holder")
    return {"ok": True, **pick(detail["data"], fields)}


async def load_summary(client, employee_code):
    result = await client.get(f"employees/{_seg(employee_code)}/summary/")
    return {"ok": True, **result["data"]} if result["ok"] else result


async def load_checkouts(client, employee_code):
    result = await client.get(f"employees/{_seg(employee_code)}/checkouts/")
    if not result["ok"]:
        return result
    rows = result["data"]["checkouts"]
    rows = sorted(rows, key=lambda row: row["status"] != "HELD")  # current ones first, stable
    return {
        "ok": True,
        "employee_code": result["data"]["employee_code"],
        "total": len(rows),
        "checkouts": [
            {name: value for name, value in row.items() if name != "id"}
            for row in rows[:MAX_LISTED]
        ],
    }


async def load_overdue(client):
    result = await client.get("reports/overdue/")
    if not result["ok"]:
        return result
    rows = result["data"]
    return {"ok": True, "total": len(rows), "overdue": rows[:MAX_LISTED]}

async def load_employees(client, active_only=True):
    params = {"is_active": "true"} if active_only else {}
    result = await client.get("employees/", params=params)
    if not result["ok"]:
        return result
    data = result["data"]
    rows = [pick(r, EMPLOYEE_FIELDS) for r in data["results"] if not active_only or r.get("is_active", True)]
    return {"ok": True, "total": data["count"], "employees": rows[:MAX_LISTED]}

def register_asset_tools(mcp, client):
    """Tools both servers share. AssetFlow itself hides other holders from employees."""

    @mcp.tool()
    async def search_assets(
        query: str | None = None,
        status: AssetStatus | None = None,
        category: AssetCategory | None = None,
    ) -> dict:
        """List assets, optionally filtered by text (name or tag), status or category."""
        return await query_assets(client, query, status, category)

    @mcp.tool()
    async def get_asset(asset_tag: str) -> dict:
        """Get one asset by its exact tag, e.g. CAM-003, including who holds it."""
        return await load_asset(client, asset_tag)