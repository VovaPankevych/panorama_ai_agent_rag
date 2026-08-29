import asyncio
from typing import Any

import httpx

from .config import Settings


class PanoramaApiError(Exception):
    def __init__(self, status: int, message: str = ""):
        self.status = status
        self.message = message
        super().__init__(f"Panorama API error {status}: {message}")


class PanoramaClient:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._http = httpx.AsyncClient(base_url=settings.base_url, timeout=settings.timeout)
        self._token: str | None = None
        self._lock = asyncio.Lock()

    async def _perform_login(self) -> None:
        resp = await self._http.post(
            "/api/v1/user/login",
            params={"email": self._settings.email, "password": self._settings.password},
        )
        if resp.status_code != 200:
            raise PanoramaApiError(resp.status_code, "login failed")
        token = (resp.json() or {}).get("jwtToken")
        if not token:
            raise PanoramaApiError(resp.status_code, "login response missing jwtToken")
        self._token = token

    async def login_and_return_jwt(self, email: str, password: str) -> str:
        """Validate credentials live and return the panorama JWT (does not mutate state)."""
        resp = await self._http.post(
            "/api/v1/user/login", params={"email": email, "password": password}
        )
        if resp.status_code != 200:
            raise PanoramaApiError(resp.status_code, "login failed")
        token = (resp.json() or {}).get("jwtToken")
        if not token:
            raise PanoramaApiError(resp.status_code, "login response missing jwtToken")
        return token

    async def get_with_token(self, path: str, params: dict | None, token: str) -> Any:
        """GET as a specific tenant using a supplied bearer token (no re-login)."""
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        resp = await self._http.get(
            path, params=clean, headers={"Authorization": f"Bearer {token}"}
        )
        if resp.status_code >= 400:
            raise PanoramaApiError(resp.status_code, resp.text[:200])
        return resp.json() if resp.content else None

    async def _login_if_needed(self, seen_token: str | None) -> None:
        async with self._lock:
            if self._token == seen_token:
                await self._perform_login()

    async def _do_get(self, path: str, params: dict | None) -> httpx.Response:
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        headers = {"Authorization": f"Bearer {self._token}"}
        return await self._http.get(path, params=clean, headers=headers)

    async def get(self, path: str, params: dict | None = None) -> Any:
        if self._token is None:
            await self._login_if_needed(None)
        resp = await self._do_get(path, params)
        if resp.status_code == 401:
            await self._login_if_needed(self._token)
            resp = await self._do_get(path, params)
            if resp.status_code == 401:
                raise PanoramaApiError(401, "unauthorized after re-login")
        if resp.status_code >= 400:
            raise PanoramaApiError(resp.status_code, resp.text[:200])
        return resp.json() if resp.content else None

    async def aclose(self) -> None:
        await self._http.aclose()
