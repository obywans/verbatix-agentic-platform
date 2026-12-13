"""HTTP client for the platform REST API. Holds the credentials in memory only and never writes them to any output."""

import os
from typing import Any

import httpx
from mcp.server.mcpserver.exceptions import ToolError


class ApiError(ToolError):
    """An error with a message that is safe to show to an AI client (no secrets). ToolError makes the SDK pass the text on."""


def _detail(resp: httpx.Response) -> str:
    try:
        d = resp.json().get("detail")
    except Exception:  # noqa: BLE001 - body is not JSON
        d = None
    if isinstance(d, list):  # FastAPI validation errors
        d = "; ".join(f"{'.'.join(str(p) for p in e.get("loc", []))}: {e.get("msg", "")}" for e in d if isinstance(e, dict))
    return str(d) if d else resp.text[:200]


class ApiClient:
    def __init__(self, base_url: str, token: str = "", email: str = "", password: str = "", transport: httpx.AsyncBaseTransport | None = None, timeout: float = 30.0):
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), transport=transport, timeout=timeout)
        self._token = token
        self._email = email
        self._password = password

    @classmethod
    def from_env(cls) -> "ApiClient":
        e = os.environ
        return cls(e.get("VERBATIX_API_URL", "http://localhost:8000"), e.get("VERBATIX_API_TOKEN", ""), e.get("VERBATIX_API_EMAIL", ""), e.get("VERBATIX_API_PASSWORD", ""))

    async def _login(self) -> None:
        if not (self._email and self._password):
            raise ApiError("not authenticated: set VERBATIX_API_TOKEN, or VERBATIX_API_EMAIL and VERBATIX_API_PASSWORD")
        r = await self._send("POST", "/api/auth/login", json={"email": self._email, "password": self._password}, auth=False)
        if r.status_code != 200:
            raise ApiError(f"login failed (HTTP {r.status_code}): {_detail(r)}")
        self._token = r.json()["access_token"]

    async def _send(self, method: str, path: str, *, params: dict | None = None, json: Any = None, auth: bool = True) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._token}"} if auth and self._token else {}
        try:
            return await self._http.request(method, path, params=params, json=json, headers=headers)
        except httpx.TransportError as e:
            raise ApiError(f"cannot reach the platform API at {self._http.base_url}: {type(e).__name__}") from None

    async def request(self, method: str, path: str, *, params: dict | None = None, json: Any = None) -> Any:
        if not self._token:
            await self._login()
        r = await self._send(method, path, params=params, json=json)
        if r.status_code == 401 and self._email and self._password:  # token expired: log in again once
            await self._login()
            r = await self._send(method, path, params=params, json=json)
        if r.is_success:
            return r.json() if r.content else None
        d = _detail(r)
        msgs = {
            401: f"authentication failed: {d}. Check VERBATIX_API_TOKEN or the login variables.",
            403: f"permission denied: {d}",
            404: f"not found: {d}",
            409: f"conflict: {d}",
            422: f"invalid input: {d}",
        }
        raise ApiError(msgs.get(r.status_code, f"platform API error (HTTP {r.status_code}): {d}"))

    async def aclose(self) -> None:
        await self._http.aclose()
