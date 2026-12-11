import asyncio
import json

import httpx
import pytest

from ops_agent.api_client import AssetFlowClient

pytestmark = pytest.mark.anyio
BASE = "http://test/api/v1"


class FakeAssetFlow:
    """Stand-in server: issues tokens, can expire them, can fail the next N calls."""

    def __init__(self):
        self.valid_token = None
        self.logins = 0
        self.calls = []
        self.fail_next = []  # status codes or "timeout", consumed in order

    def handler(self, request):
        path = request.url.path.removeprefix("/api/v1/")
        self.calls.append((request.method, path))
        if path == "auth/login/":
            if json.loads(request.content)["password"] != "pw":
                return httpx.Response(401, json={"detail": "No active account"})
            self.logins += 1
            self.valid_token = f"tok{self.logins}"
            return httpx.Response(200, json={"access": self.valid_token})
        if request.headers.get("Authorization") != f"Bearer {self.valid_token}":
            return httpx.Response(401, json={"detail": "Token is invalid or expired"})
        if self.fail_next:
            failure = self.fail_next.pop(0)
            if failure == "timeout":
                raise httpx.ConnectTimeout("timed out", request=request)
            return httpx.Response(failure, json={"detail": f"error {failure}"})
        return httpx.Response(200, json={"path": path})


@pytest.fixture
def server():
    return FakeAssetFlow()


def make_client(server, password="pw"):
    return AssetFlowClient(
        BASE, "admin", password,
        transport=httpx.MockTransport(server.handler),
        retry_delays=(0, 0),
    )


async def test_expired_token_relogins_once_and_succeeds(server):
    client = make_client(server)
    assert (await client.get("assets/"))["ok"]

    server.valid_token = "rotated"  # server expires tok1
    result = await client.get("assets/")

    assert result["ok"]
    assert server.logins == 2


async def test_bad_password_is_unauthorized_without_looping(server):
    result = await make_client(server, password="wrong").get("assets/")

    assert result["error"] == "unauthorized"
    assert server.calls.count(("POST", "auth/login/")) == 2


async def test_concurrent_calls_share_one_login(server):
    client = make_client(server)

    results = await asyncio.gather(*(client.get("assets/") for _ in range(5)))

    assert all(r["ok"] for r in results)
    assert server.logins == 1


async def test_get_retries_5xx_and_timeouts(server):
    server.fail_next = [503, "timeout"]

    result = await make_client(server).get("assets/")

    assert result["ok"]
    assert server.calls.count(("GET", "assets/")) == 3


async def test_get_gives_up_after_three_attempts(server):
    server.fail_next = [500, 500, 500, 500]

    result = await make_client(server).get("assets/")

    assert result["error"] == "unavailable"
    assert server.calls.count(("GET", "assets/")) == 3


async def test_post_is_not_retried_by_default(server):
    server.fail_next = [503]

    result = await make_client(server).post("plans/", {"operations": []})

    assert result["error"] == "unavailable"
    assert server.calls.count(("POST", "plans/")) == 1


async def test_idempotent_post_is_retried_when_asked(server):
    server.fail_next = [503]

    result = await make_client(server).post("plans/x/execute/", retry=True)

    assert result["ok"]
    assert server.calls.count(("POST", "plans/x/execute/")) == 2


@pytest.mark.parametrize(
    "status, kind",
    [(400, "invalid"), (403, "forbidden"), (404, "not_found"), (409, "conflict")],
)
async def test_client_errors_map_and_keep_detail(server, status, kind):
    server.fail_next = [status]

    result = await make_client(server).get("assets/")

    assert result == {
        "ok": False, "status": status, "error": kind,
        "detail": {"detail": f"error {status}"},
    }
    assert server.calls.count(("GET", "assets/")) == 1