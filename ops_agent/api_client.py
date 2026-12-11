import asyncio

import httpx

ERROR_KINDS = {
    400: "invalid",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
}
RETRY_DELAYS = (0.5, 1.0)  # 3 attempts in total
TIMEOUT_SECONDS = 10.0


def _to_result(response):
    try:
        body = response.json()
    except ValueError:
        body = response.text[:500]  # e.g. an HTML 500 page
    if response.is_success:
        return {"ok": True, "status": response.status_code, "data": body}
    kind = (
        "unavailable"
        if response.status_code >= 500
        else ERROR_KINDS.get(response.status_code, "invalid")
    )
    return {"ok": False, "status": response.status_code, "error": kind, "detail": body}


class AssetFlowClient:
    """Async AssetFlow client. Never raises on HTTP or network errors: returns a result dict.

    Success: {"ok": True, "status", "data"}. Failure: {"ok": False, "status", "error", "detail"}.
    """

    def __init__(self, base_url, username, password, *, transport=None, retry_delays=RETRY_DELAYS):
        self._http = httpx.AsyncClient(base_url=base_url, timeout=TIMEOUT_SECONDS, transport=transport)
        self._username = username
        self._password = password
        self._retry_delays = retry_delays
        self._token = None
        self._login_lock = asyncio.Lock()

    async def aclose(self):
        await self._http.aclose()

    async def get(self, path, params=None):
        return await self._request("GET", path, retry=True, params=params)

    async def post(self, path, json=None, *, retry=False):
        """retry=True only for idempotent POSTs (plan execute)."""
        return await self._request("POST", path, retry=retry, json=json)

    async def _request(self, method, path, *, retry, **kwargs):
        delays = self._retry_delays if retry else ()
        for delay in (*delays, None):
            try:
                result = _to_result(await self._send(method, path, **kwargs))
            except httpx.TransportError as exc:  # connect errors and timeouts
                result = {"ok": False, "status": None, "error": "unavailable", "detail": str(exc)}
            if result["error" if not result["ok"] else "ok"] != "unavailable" or delay is None:
                return result
            await asyncio.sleep(delay)

    async def _send(self, method, path, **kwargs):
        if self._token is None:
            await self._login(stale_token=None)
        token = self._token
        response = await self._http.request(method, path, headers=self._auth(), **kwargs)
        if response.status_code == 401:
            # Auth is checked before the view runs, so resending cannot double-write.
            await self._login(stale_token=token)
            response = await self._http.request(method, path, headers=self._auth(), **kwargs)
        return response

    async def _login(self, *, stale_token):
        async with self._login_lock:
            if self._token is not None and self._token != stale_token:
                return  # a concurrent call already logged in
            response = await self._http.post(
                "auth/login/",
                json={"username": self._username, "password": self._password},
            )
            self._token = response.json().get("access") if response.status_code == 200 else None

    def _auth(self):
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}