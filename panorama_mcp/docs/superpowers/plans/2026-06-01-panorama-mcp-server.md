# Panorama Studio MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local, read-only MCP server that lets Claude Desktop query the Panorama Studio admin API (bookings, clients, statistics, halls, equipment) in plain language.

**Architecture:** A thin async API client (`PanoramaClient`) owns auth — it logs in with email/password, caches the JWT in memory, attaches it as a bearer token, and re-logs-in once on a 401. A FastMCP server registers ~11 small `@mcp.tool()` functions; each maps inputs to one `client.get(...)` call, trims the response, and converts errors to readable strings. Runs over stdio.

**Tech Stack:** Python ≥ 3.10, `uv`, `mcp[cli]` (FastMCP), `httpx`, `pydantic` / `pydantic-settings`; tests with `pytest`, `pytest-asyncio`, `respx`.

**Spec:** [docs/superpowers/specs/2026-06-01-panorama-mcp-server-design.md](../specs/2026-06-01-panorama-mcp-server-design.md) · **Branch:** `feat/mcp-server`

**Reference (read-only):** Swagger `https://api.panorama-studio.com.ua/swagger/v1/swagger.json`; React hook types under `Panorama apps/panorama_admin_booking/src/api/hooks/` confirm field names.

---

## File structure

| File | Responsibility |
|---|---|
| `pyproject.toml` | Package metadata, deps, `panorama-mcp` script, pytest config |
| `.gitignore`, `.env.example` | Ignore secrets/venv; document env vars |
| `src/panorama_mcp/__init__.py` | Package marker |
| `src/panorama_mcp/config.py` | `Settings` from env (`get_settings()`) |
| `src/panorama_mcp/client.py` | `PanoramaClient` (login, token cache, 401 retry, `get()`), `PanoramaApiError` |
| `src/panorama_mcp/formatting.py` | `pick()`, `paginated()` response shaping |
| `src/panorama_mcp/statistics.py` | `compute_password()`, `build_stats_params()` |
| `src/panorama_mcp/server.py` | FastMCP instance, `panorama()` accessor, error guard, all tools, field whitelists |
| `src/panorama_mcp/__main__.py` | `main()` → `mcp.run()` (stdio) |
| `tests/` | `test_config.py`, `test_client.py`, `test_formatting.py`, `test_statistics.py`, `test_server.py`, `test_tools_core.py`, `test_tools_support.py`, `fakes.py` |

---

## Task 1: Project scaffolding

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `src/panorama_mcp/__init__.py`, `tests/__init__.py`, `tests/test_smoke.py`

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[project]
name = "panorama-mcp"
version = "0.1.0"
description = "Read-only MCP server for the Panorama Studio admin API"
requires-python = ">=3.10"
dependencies = [
    "mcp[cli]>=1.2.0",
    "httpx>=0.27",
    "pydantic>=2",
    "pydantic-settings>=2",
]

[project.scripts]
panorama-mcp = "panorama_mcp.__main__:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/panorama_mcp"]

[dependency-groups]
dev = ["pytest>=8", "pytest-asyncio>=0.23", "respx>=0.21"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

- [ ] **Step 2: Create `.gitignore` and `.env.example`**

`.gitignore`:
```
.env
.venv/
__pycache__/
*.pyc
.pytest_cache/
dist/
```

`.env.example`:
```
PANORAMA_BASE_URL=https://api.panorama-studio.com.ua
PANORAMA_EMAIL=you@panorama-studio.com.ua
PANORAMA_PASSWORD=your-password
PANORAMA_TIMEOUT=30
```

- [ ] **Step 3: Create empty package/test markers**

Create `src/panorama_mcp/__init__.py` containing only:
```python
"""Panorama Studio read-only MCP server."""
```
Create `tests/__init__.py` as an empty file.

- [ ] **Step 4: Write the smoke test**

`tests/test_smoke.py`:
```python
def test_package_imports():
    import panorama_mcp  # noqa: F401
```

- [ ] **Step 5: Sync and run tests**

Run: `uv sync && uv run pytest -q`
Expected: dependencies install; `1 passed`.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml .gitignore .env.example src/ tests/
git commit -m "chore: scaffold panorama-mcp package"
```

---

## Task 2: Config (`config.py`)

**Files:**
- Create: `src/panorama_mcp/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing test**

`tests/test_config.py`:
```python
import pydantic
import pytest

from panorama_mcp.config import Settings, get_settings


def test_defaults_and_required(monkeypatch):
    monkeypatch.setenv("PANORAMA_EMAIL", "a@b.c")
    monkeypatch.setenv("PANORAMA_PASSWORD", "pw")
    monkeypatch.delenv("PANORAMA_BASE_URL", raising=False)
    monkeypatch.delenv("PANORAMA_TIMEOUT", raising=False)
    s = Settings(_env_file=None)
    assert s.base_url == "https://api.panorama-studio.com.ua"
    assert s.email == "a@b.c"
    assert s.password == "pw"
    assert s.timeout == 30.0


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("PANORAMA_EMAIL", "a@b.c")
    monkeypatch.setenv("PANORAMA_PASSWORD", "pw")
    monkeypatch.setenv("PANORAMA_BASE_URL", "https://example.test")
    monkeypatch.setenv("PANORAMA_TIMEOUT", "5")
    s = Settings(_env_file=None)
    assert s.base_url == "https://example.test"
    assert s.timeout == 5.0


def test_missing_credentials_raise(monkeypatch):
    monkeypatch.delenv("PANORAMA_EMAIL", raising=False)
    monkeypatch.delenv("PANORAMA_PASSWORD", raising=False)
    with pytest.raises(pydantic.ValidationError):
        Settings(_env_file=None)


def test_get_settings_is_cached(monkeypatch):
    monkeypatch.setenv("PANORAMA_EMAIL", "a@b.c")
    monkeypatch.setenv("PANORAMA_PASSWORD", "pw")
    get_settings.cache_clear()
    assert get_settings() is get_settings()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_config.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.config'`.

- [ ] **Step 3: Write minimal implementation**

`src/panorama_mcp/config.py`:
```python
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="PANORAMA_", env_file=".env", extra="ignore"
    )

    base_url: str = "https://api.panorama-studio.com.ua"
    email: str
    password: str
    timeout: float = 30.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_config.py -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/config.py tests/test_config.py
git commit -m "feat: env-based settings"
```

---

## Task 3: API client — login + authenticated GET

**Files:**
- Create: `src/panorama_mcp/client.py`
- Test: `tests/test_client.py`

- [ ] **Step 1: Write the failing test**

`tests/test_client.py`:
```python
import httpx
import respx

from panorama_mcp.client import PanoramaClient
from panorama_mcp.config import Settings


def _settings():
    return Settings(_env_file=None, base_url="https://api.test", email="a@b.c", password="pw", timeout=5.0)


async def test_logs_in_then_fetches_with_bearer():
    with respx.mock:
        login = respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "T"})
        )
        booking = respx.get("https://api.test/admin/api/v1/booking").mock(
            return_value=httpx.Response(200, json={"bookings": []})
        )
        client = PanoramaClient(_settings())
        data = await client.get("/admin/api/v1/booking")
        await client.aclose()

    assert data == {"bookings": []}
    assert login.called
    assert booking.calls[0].request.headers["Authorization"] == "Bearer T"


async def test_get_passes_query_params_and_strips_none():
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "T"})
        )
        route = respx.get("https://api.test/admin/api/v1/booking").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        client = PanoramaClient(_settings())
        await client.get("/admin/api/v1/booking", {"page": 1, "hallId": None})
        await client.aclose()

    sent = route.calls[0].request.url
    assert "page=1" in str(sent)
    assert "hallId" not in str(sent)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_client.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.client'`.

- [ ] **Step 3: Write minimal implementation**

`src/panorama_mcp/client.py`:
```python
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
        if resp.status_code >= 400:
            raise PanoramaApiError(resp.status_code, resp.text[:200])
        return resp.json() if resp.content else None

    async def aclose(self) -> None:
        await self._http.aclose()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_client.py -q`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/client.py tests/test_client.py
git commit -m "feat: api client with login and authenticated GET"
```

---

## Task 4: API client — 401 re-login, error mapping, single-login concurrency

**Files:**
- Modify: `src/panorama_mcp/client.py` (replace the `get` method)
- Test: `tests/test_client.py` (append tests)

- [ ] **Step 1: Write the failing tests (append)**

Append to `tests/test_client.py`:
```python
import asyncio

import pytest

from panorama_mcp.client import PanoramaApiError


async def test_relogins_once_on_401_then_retries():
    with respx.mock:
        login = respx.post("https://api.test/api/v1/user/login").mock(
            side_effect=[
                httpx.Response(200, json={"jwtToken": "T1"}),
                httpx.Response(200, json={"jwtToken": "T2"}),
            ]
        )
        booking = respx.get("https://api.test/admin/api/v1/booking").mock(
            side_effect=[httpx.Response(401), httpx.Response(200, json={"ok": True})]
        )
        client = PanoramaClient(_settings())
        data = await client.get("/admin/api/v1/booking")
        await client.aclose()

    assert data == {"ok": True}
    assert login.call_count == 2
    assert booking.calls[1].request.headers["Authorization"] == "Bearer T2"


async def test_second_401_raises():
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "T"})
        )
        respx.get("https://api.test/admin/api/v1/booking").mock(
            return_value=httpx.Response(401)
        )
        client = PanoramaClient(_settings())
        with pytest.raises(PanoramaApiError) as ei:
            await client.get("/admin/api/v1/booking")
        await client.aclose()
    assert ei.value.status == 401


async def test_non_2xx_raises():
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "T"})
        )
        respx.get("https://api.test/admin/api/v1/booking").mock(
            return_value=httpx.Response(500, text="boom")
        )
        client = PanoramaClient(_settings())
        with pytest.raises(PanoramaApiError) as ei:
            await client.get("/admin/api/v1/booking")
        await client.aclose()
    assert ei.value.status == 500


async def test_concurrent_gets_login_once():
    with respx.mock:
        login = respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "T"})
        )
        respx.get("https://api.test/admin/api/v1/booking").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        client = PanoramaClient(_settings())
        await asyncio.gather(
            client.get("/admin/api/v1/booking"),
            client.get("/admin/api/v1/booking"),
        )
        await client.aclose()
    assert login.call_count == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_client.py -q`
Expected: FAIL — `test_relogins_once_on_401_then_retries` (no retry; gets the 401 body error) and `test_second_401_raises` may error differently; the 401 path isn't handled yet.

- [ ] **Step 3: Replace the `get` method**

In `src/panorama_mcp/client.py`, replace the entire `get` method with:
```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_client.py -q`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/client.py tests/test_client.py
git commit -m "feat: 401 auto-refresh, error mapping, single-login concurrency"
```

---

## Task 5: Formatting helpers (`formatting.py`)

**Files:**
- Create: `src/panorama_mcp/formatting.py`
- Test: `tests/test_formatting.py`

- [ ] **Step 1: Write the failing test**

`tests/test_formatting.py`:
```python
from panorama_mcp.formatting import paginated, pick


def test_pick_keeps_only_present_listed_keys():
    assert pick({"a": 1, "b": 2, "c": 3}, ["a", "c", "z"]) == {"a": 1, "c": 3}


def test_paginated_envelope():
    assert paginated([1, 2], total=5, page=2, page_size=20) == {
        "total_count": 5,
        "page": 2,
        "page_size": 20,
        "items": [1, 2],
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_formatting.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.formatting'`.

- [ ] **Step 3: Write minimal implementation**

`src/panorama_mcp/formatting.py`:
```python
from typing import Any, Iterable


def pick(obj: dict, keys: Iterable[str]) -> dict:
    return {k: obj.get(k) for k in keys if k in obj}


def paginated(items: list, total: int, page: int, page_size: int) -> dict[str, Any]:
    return {"total_count": total, "page": page, "page_size": page_size, "items": items}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_formatting.py -q`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/formatting.py tests/test_formatting.py
git commit -m "feat: response shaping helpers"
```

---

## Task 6: Statistics helpers (`statistics.py`)

**Files:**
- Create: `src/panorama_mcp/statistics.py`
- Test: `tests/test_statistics.py`

- [ ] **Step 1: Write the failing test**

`tests/test_statistics.py`:
```python
from datetime import datetime

from panorama_mcp.statistics import build_stats_params, compute_password


def test_compute_password_is_minute_times_three():
    assert compute_password(7) == 21
    assert compute_password(0) == 0


def test_build_stats_params():
    now = datetime(2026, 5, 20, 13, 7, 0)
    assert build_stats_params("2026-05-20", now) == {
        "date": "2026-05-20",
        "password": 21,
        "isHtml": "false",
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_statistics.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.statistics'`.

- [ ] **Step 3: Write minimal implementation**

`src/panorama_mcp/statistics.py`:
```python
from datetime import datetime


def compute_password(minute: int) -> int:
    """Replicates the web app's time-based check: current minute * 3."""
    return minute * 3


def build_stats_params(date: str, now: datetime) -> dict:
    return {"date": date, "password": compute_password(now.minute), "isHtml": "false"}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_statistics.py -q`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/statistics.py tests/test_statistics.py
git commit -m "feat: statistics password + params helper"
```

---

## Task 7: Server bootstrap (FastMCP, client accessor, error guard, fakes)

**Files:**
- Create: `src/panorama_mcp/server.py`
- Create: `tests/fakes.py`
- Test: `tests/test_server.py`

- [ ] **Step 1: Write the failing test**

`tests/test_server.py`:
```python
import panorama_mcp.server as server
from panorama_mcp.client import PanoramaApiError


async def test_guarded_passes_value_through():
    async def ok():
        return {"x": 1}

    assert await server._guarded(ok()) == {"x": 1}


async def test_guarded_maps_api_error_to_string():
    async def boom():
        raise PanoramaApiError(500, "nope")

    out = await server._guarded(boom())
    assert isinstance(out, str)
    assert "500" in out and "nope" in out


def test_format_error_401_mentions_credentials():
    msg = server._format_error(PanoramaApiError(401, ""))
    assert "PANORAMA_EMAIL" in msg


def test_panorama_is_lazy_singleton(monkeypatch):
    server._client = None
    created = []

    class Dummy:
        def __init__(self, settings):
            created.append(settings)

    monkeypatch.setattr(server, "PanoramaClient", Dummy)
    monkeypatch.setattr(server, "get_settings", lambda: "S")
    a = server.panorama()
    b = server.panorama()
    assert a is b
    assert created == ["S"]
    server._client = None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_server.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.server'`.

- [ ] **Step 3: Write minimal implementation**

`src/panorama_mcp/server.py`:
```python
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

from .client import PanoramaApiError, PanoramaClient
from .config import get_settings
from .formatting import paginated, pick
from .statistics import build_stats_params

mcp = FastMCP("panorama")

_client: PanoramaClient | None = None

BOOKING_FIELDS = [
    "bookingId", "hallId", "hallName", "startDate", "endDate", "durationSeconds",
    "clientName", "clientPhoneNumber", "paymentStatus", "price",
    "priceWithDiscounts", "alreadyPaid", "clientComment",
]
FULL_CLIENT_FIELDS = [
    "id", "name", "phoneNumber", "email", "isInBlackList", "discountPercentage",
    "balance", "totalBookingsCount", "totalBookingHours", "totalClientIncome",
    "totalDeletedBookingsCount",
]
QUICK_CLIENT_FIELDS = ["id", "name", "phone", "email"]


def panorama() -> PanoramaClient:
    global _client
    if _client is None:
        _client = PanoramaClient(get_settings())
    return _client


def _format_error(e: PanoramaApiError) -> str:
    if e.status == 401:
        return (
            "Could not authenticate to the Panorama API — "
            "check PANORAMA_EMAIL / PANORAMA_PASSWORD."
        )
    return f"Panorama API error {e.status}: {e.message}"


async def _guarded(coro) -> Any:
    try:
        return await coro
    except PanoramaApiError as e:
        return _format_error(e)
    except httpx.TimeoutException:
        return "Request timed out talking to the Panorama API."
```

`tests/fakes.py`:
```python
class FakeClient:
    """Stand-in for PanoramaClient in tool tests; records calls."""

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    async def get(self, path, params=None):
        self.calls.append((path, params))
        if self.error is not None:
            raise self.error
        return self.response
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_server.py -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_server.py tests/fakes.py
git commit -m "feat: server bootstrap, client accessor, error guard"
```

---

## Task 8: Tool `get_bookings`

**Files:**
- Modify: `src/panorama_mcp/server.py` (append tool)
- Test: `tests/test_tools_core.py`

- [ ] **Step 1: Write the failing test**

`tests/test_tools_core.py`:
```python
import panorama_mcp.server as server
from panorama_mcp.client import PanoramaApiError
from tests.fakes import FakeClient


async def test_get_bookings_maps_params_and_trims(monkeypatch):
    fake = FakeClient(response={
        "bookings": [{"bookingId": 1, "hallName": "Hall A", "secret": "x"}],
        "totalCount": 1,
    })
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.get_bookings(
        start_date="2026-06-01", end_date="2026-06-01", page=1, page_size=50
    )

    path, params = fake.calls[0]
    assert path == "/admin/api/v1/booking"
    assert params["startDate"] == "2026-06-01"
    assert params["endDate"] == "2026-06-01"
    assert params["sendDeleted"] is False
    assert result["total_count"] == 1
    assert result["items"] == [{"bookingId": 1, "hallName": "Hall A"}]


async def test_get_bookings_error_returns_message(monkeypatch):
    monkeypatch.setattr(server, "panorama", lambda: FakeClient(error=PanoramaApiError(500, "boom")))
    result = await server.get_bookings()
    assert "Panorama API error 500" in result
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: FAIL — `AttributeError: module 'panorama_mcp.server' has no attribute 'get_bookings'`.

- [ ] **Step 3: Append implementation to `server.py`**

```python
@mcp.tool()
async def get_bookings(
    start_date: str | None = None,
    end_date: str | None = None,
    hall_id: int | None = None,
    client_id: int | None = None,
    page: int = 1,
    page_size: int = 50,
    order: str | None = None,
    filtering: str | None = None,
    include_deleted: bool = False,
) -> Any:
    """List/filter bookings. Dates are yyyy-MM-dd. For 'today' pass today's date as
    both start_date and end_date. order/filtering accept the API's enum values."""

    async def run():
        params = {
            "startDate": start_date, "endDate": end_date, "hallId": hall_id,
            "clientId": client_id, "page": page, "pageSize": page_size,
            "order": order, "filtering": filtering, "sendDeleted": include_deleted,
        }
        data = await panorama().get("/admin/api/v1/booking", params) or {}
        items = [pick(b, BOOKING_FIELDS) for b in data.get("bookings", [])]
        return paginated(items, data.get("totalCount", len(items)), page, page_size)

    return await _guarded(run())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_core.py
git commit -m "feat: get_bookings tool"
```

---

## Task 9: Tool `get_booking`

**Files:**
- Modify: `src/panorama_mcp/server.py`
- Test: `tests/test_tools_core.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
async def test_get_booking_uses_detail_endpoint(monkeypatch):
    fake = FakeClient(response={"bookingId": 42, "totalPrice": 500})
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.get_booking(booking_id=42)

    assert fake.calls[0][0] == "/api/v1/booking/42"
    assert result == {"bookingId": 42, "totalPrice": 500}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools_core.py::test_get_booking_uses_detail_endpoint -q`
Expected: FAIL — `AttributeError: ... has no attribute 'get_booking'`.

- [ ] **Step 3: Append implementation to `server.py`**

```python
@mcp.tool()
async def get_booking(booking_id: int) -> Any:
    """Full detail for one booking: hall, equipment, client, payment."""

    async def run():
        return await panorama().get(f"/api/v1/booking/{booking_id}")

    return await _guarded(run())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_core.py
git commit -m "feat: get_booking tool"
```

---

## Task 10: Tool `search_clients` (quick search, min 3 chars)

**Files:**
- Modify: `src/panorama_mcp/server.py`
- Test: `tests/test_tools_core.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
async def test_search_clients_requires_three_chars(monkeypatch):
    fake = FakeClient(response={"clients": []})
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.search_clients(query="ab")

    assert "at least 3" in result
    assert fake.calls == []  # no API call made


async def test_search_clients_maps_query_and_trims(monkeypatch):
    fake = FakeClient(response={"clients": [{"id": 1, "name": "Olena", "phone": "099", "email": "o@x", "junk": 1}]})
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.search_clients(query="Olena")

    path, params = fake.calls[0]
    assert path == "/admin/api/v1/booking/clients"
    assert params["quickSearch"] == "Olena"
    assert result["items"] == [{"id": 1, "name": "Olena", "phone": "099", "email": "o@x"}]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: FAIL — `AttributeError: ... has no attribute 'search_clients'`.

- [ ] **Step 3: Append implementation to `server.py`**

```python
@mcp.tool()
async def search_clients(query: str, page: int = 1, page_size: int = 20) -> Any:
    """Quick search clients by name or phone (minimum 3 characters)."""
    if len(query.strip()) < 3:
        return "Please provide at least 3 characters to search clients."

    async def run():
        params = {"quickSearch": query, "page": page, "pageSize": page_size}
        data = await panorama().get("/admin/api/v1/booking/clients", params) or {}
        items = [pick(c, QUICK_CLIENT_FIELDS) for c in data.get("clients", [])]
        return {"items": items}

    return await _guarded(run())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_core.py
git commit -m "feat: search_clients tool"
```

---

## Task 11: Tool `get_clients` (full directory with stats)

**Files:**
- Modify: `src/panorama_mcp/server.py`
- Test: `tests/test_tools_core.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
async def test_get_clients_maps_pascalcase_params(monkeypatch):
    fake = FakeClient(response={
        "clients": [{"id": 1, "name": "Ann", "balance": 50, "junk": 9}],
        "totalCount": 1,
    })
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.get_clients(search="Ann", in_blacklist=False, sort_by="name",
                                      sort_direction="asc", page=2, page_size=10)

    path, params = fake.calls[0]
    assert path == "/admin/api/v1/clients"
    assert params["Search"] == "Ann"
    assert params["IsInBlackList"] is False
    assert params["SortBy"] == "name"
    assert params["SortDirection"] == "asc"
    assert params["PageNumber"] == 2
    assert params["PageSize"] == 10
    assert result["total_count"] == 1
    assert result["items"] == [{"id": 1, "name": "Ann", "balance": 50}]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: FAIL — `AttributeError: ... has no attribute 'get_clients'`.

- [ ] **Step 3: Append implementation to `server.py`**

```python
@mcp.tool()
async def get_clients(
    search: str | None = None,
    in_blacklist: bool | None = None,
    sort_by: str | None = None,
    sort_direction: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> Any:
    """Client directory with stats (balance, totals, blacklist, discount)."""

    async def run():
        params = {
            "Search": search, "IsInBlackList": in_blacklist, "SortBy": sort_by,
            "SortDirection": sort_direction, "PageNumber": page, "PageSize": page_size,
        }
        data = await panorama().get("/admin/api/v1/clients", params) or {}
        items = [pick(c, FULL_CLIENT_FIELDS) for c in data.get("clients", [])]
        return paginated(items, data.get("totalCount", len(items)), page, page_size)

    return await _guarded(run())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_core.py
git commit -m "feat: get_clients tool"
```

---

## Task 12: Tool `get_client` (single client detail)

**Files:**
- Modify: `src/panorama_mcp/server.py`
- Test: `tests/test_tools_core.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
async def test_get_client_uses_client_detail_endpoint(monkeypatch):
    fake = FakeClient(response={"id": 7, "name": "Ihor"})
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.get_client(client_id=7)

    assert fake.calls[0][0] == "/admin/api/v1/booking/client/7"
    assert result == {"id": 7, "name": "Ihor"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: FAIL — `AttributeError: ... has no attribute 'get_client'`.

- [ ] **Step 3: Append implementation to `server.py`**

```python
@mcp.tool()
async def get_client(client_id: int) -> Any:
    """Detail for a single client by id."""

    async def run():
        return await panorama().get(f"/admin/api/v1/booking/client/{client_id}")

    return await _guarded(run())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_core.py
git commit -m "feat: get_client tool"
```

---

## Task 13: Tool `get_statistics`

**Files:**
- Modify: `src/panorama_mcp/server.py` (append; add `from datetime import datetime` to imports)
- Test: `tests/test_tools_core.py` (append)

- [ ] **Step 1: Write the failing test (append)**

```python
async def test_get_statistics_calls_endpoint_with_password(monkeypatch):
    fake = FakeClient(response={"revenue": 1000})
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.get_statistics(date="2026-05-20")

    path, params = fake.calls[0]
    assert path == "/api/v1/booking/statistics"
    assert params["date"] == "2026-05-20"
    assert params["isHtml"] == "false"
    assert "password" in params
    assert result == {"revenue": 1000}


async def test_get_statistics_html_only_returns_note(monkeypatch):
    monkeypatch.setattr(server, "panorama", lambda: FakeClient(response=None))
    result = await server.get_statistics(date="2026-05-20")
    assert "HTML" in result
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: FAIL — `AttributeError: ... has no attribute 'get_statistics'`.

- [ ] **Step 3: Update imports and append implementation to `server.py`**

At the top of `server.py`, change the stdlib import line to:
```python
from datetime import datetime
from typing import Any
```
Append the tool:
```python
@mcp.tool()
async def get_statistics(date: str) -> Any:
    """Booking statistics for a date (yyyy-MM-dd): revenue, counts, per-hall breakdown."""

    async def run():
        params = build_stats_params(date, datetime.now())
        data = await panorama().get("/api/v1/booking/statistics", params)
        if data is None:
            return (
                "The statistics endpoint returned no JSON (it may only support the HTML "
                "view). This needs verification against the live API."
            )
        return data

    return await _guarded(run())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_tools_core.py -q`
Expected: PASS (all core-tool tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_core.py
git commit -m "feat: get_statistics tool"
```

---

## Task 14: Supporting tools (halls, slots, dates, equipment, comments)

**Files:**
- Modify: `src/panorama_mcp/server.py` (append five tools)
- Test: `tests/test_tools_support.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_tools_support.py`:
```python
import panorama_mcp.server as server
from tests.fakes import FakeClient


async def test_get_halls(monkeypatch):
    fake = FakeClient(response={"halls": []})
    monkeypatch.setattr(server, "panorama", lambda: fake)
    result = await server.get_halls()
    assert fake.calls[0][0] == "/api/v1/halls"
    assert result == {"halls": []}


async def test_get_available_slots(monkeypatch):
    fake = FakeClient(response={"slots": []})
    monkeypatch.setattr(server, "panorama", lambda: fake)
    await server.get_available_slots(hall_id=3, date="2026-06-01")
    path, params = fake.calls[0]
    assert path == "/api/v1/halls/3/slots"
    assert params["date"] == "2026-06-01"


async def test_get_available_dates(monkeypatch):
    fake = FakeClient(response={"dates": []})
    monkeypatch.setattr(server, "panorama", lambda: fake)
    await server.get_available_dates(hall_id=3)
    assert fake.calls[0][0] == "/api/v1/halls/3/dates"


async def test_get_equipment(monkeypatch):
    fake = FakeClient(response={"equipment": []})
    monkeypatch.setattr(server, "panorama", lambda: fake)
    await server.get_equipment(start_date="2026-06-01T10:00:00", end_date="2026-06-01T12:00:00")
    path, params = fake.calls[0]
    assert path == "/api/v1/booking/equipment/available"
    assert params["startDate"] == "2026-06-01T10:00:00"
    assert params["endDate"] == "2026-06-01T12:00:00"


async def test_get_booking_comments(monkeypatch):
    fake = FakeClient(response={"comments": []})
    monkeypatch.setattr(server, "panorama", lambda: fake)
    await server.get_booking_comments(date="2026-06-01")
    path, params = fake.calls[0]
    assert path == "/admin/api/v1/booking/comments"
    assert params["date"] == "2026-06-01"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_tools_support.py -q`
Expected: FAIL — `AttributeError` for `get_halls` (and the rest).

- [ ] **Step 3: Append the five tools to `server.py`**

```python
@mcp.tool()
async def get_halls() -> Any:
    """List all halls (studios) with pricing and details."""

    async def run():
        return await panorama().get("/api/v1/halls")

    return await _guarded(run())


@mcp.tool()
async def get_available_slots(hall_id: int, date: str) -> Any:
    """Available time slots for a hall on a date (yyyy-MM-dd)."""

    async def run():
        return await panorama().get(f"/api/v1/halls/{hall_id}/slots", {"date": date})

    return await _guarded(run())


@mcp.tool()
async def get_available_dates(hall_id: int) -> Any:
    """Available booking dates for a hall."""

    async def run():
        return await panorama().get(f"/api/v1/halls/{hall_id}/dates")

    return await _guarded(run())


@mcp.tool()
async def get_equipment(start_date: str, end_date: str, booking_id: int | None = None) -> Any:
    """Equipment available between start and end datetimes (ISO 8601)."""

    async def run():
        params = {"startDate": start_date, "endDate": end_date, "bookingId": booking_id}
        return await panorama().get("/api/v1/booking/equipment/available", params)

    return await _guarded(run())


@mcp.tool()
async def get_booking_comments(date: str) -> Any:
    """Booking comments/notes for a date (yyyy-MM-dd)."""

    async def run():
        return await panorama().get("/admin/api/v1/booking/comments", {"date": date})

    return await _guarded(run())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_tools_support.py -q`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_support.py
git commit -m "feat: supporting tools (halls, slots, dates, equipment, comments)"
```

---

## Task 15: Entry point + tool registry check

**Files:**
- Create: `src/panorama_mcp/__main__.py`
- Test: `tests/test_server.py` (append)

- [ ] **Step 1: Write the failing test (append to `tests/test_server.py`)**

```python
async def test_all_eleven_tools_registered():
    tools = await server.mcp.list_tools()
    names = {t.name for t in tools}
    expected = {
        "get_bookings", "get_booking", "search_clients", "get_clients", "get_client",
        "get_statistics", "get_halls", "get_available_slots", "get_available_dates",
        "get_equipment", "get_booking_comments",
    }
    assert expected <= names


def test_main_is_callable():
    from panorama_mcp.__main__ import main
    assert callable(main)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_server.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.__main__'` (and the registry test fails if any tool name is missing).

- [ ] **Step 3: Write `__main__.py`**

`src/panorama_mcp/__main__.py`:
```python
from .server import mcp


def main() -> None:
    """Run the Panorama MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest -q`
Expected: PASS — full suite green.

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/__main__.py tests/test_server.py
git commit -m "feat: stdio entry point + tool registry test"
```

---

## Task 16: README + manual smoke test

**Files:**
- Create/replace: `README.md`

- [ ] **Step 1: Write `README.md`**

````markdown
# Panorama Studio MCP Server

Read-only [MCP](https://modelcontextprotocol.io) server exposing the Panorama Studio
admin API to Claude Desktop: bookings, clients, statistics, halls, equipment.

## Setup

1. Install [uv](https://docs.astral.sh/uv/): `curl -LsSf https://astral.sh/uv/install.sh | sh`
2. `uv sync`
3. `cp .env.example .env` and fill in `PANORAMA_EMAIL` / `PANORAMA_PASSWORD`.

## Test it locally (MCP Inspector)

```bash
uv run mcp dev src/panorama_mcp/server.py
```
Open the printed URL; you should see 11 tools. Try `get_bookings` with today's date.

## Add to Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "panorama": {
      "command": "uv",
      "args": ["--directory", "/Users/vki/Desktop/panorama_mcp", "run", "panorama-mcp"],
      "env": {
        "PANORAMA_EMAIL": "you@panorama-studio.com.ua",
        "PANORAMA_PASSWORD": "your-password"
      }
    }
  }
}
```
Restart Claude Desktop, open the tools (hammer) icon, and ask: *"Show today's bookings."*

## Tools

`get_bookings`, `get_booking`, `search_clients`, `get_clients`, `get_client`,
`get_statistics`, `get_halls`, `get_available_slots`, `get_available_dates`,
`get_equipment`, `get_booking_comments`.

## Development

```bash
uv run pytest -q
```
````

- [ ] **Step 2: Run the manual smoke test (requires real credentials in `.env`)**

1. `uv run mcp dev src/panorama_mcp/server.py` → Inspector lists 11 tools with schemas.
2. Call `get_bookings` with `start_date`/`end_date` = today → returns a booking list (or an empty `items` list with `total_count`).
3. Call `get_statistics` with a known busy `date` (e.g. `2026-05-20`).
   - If JSON returns → done.
   - If it returns the "no JSON / HTML" note → record the actual response shape and open a follow-up to parse HTML or find the JSON variant (spec §3 open item).

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: README with install + smoke test steps"
```

---

## Definition of done (v1)

- `uv run pytest -q` fully green; no real network in unit tests.
- 11 read-only tools registered (verified by `test_all_eleven_tools_registered`).
- Auth with 401 auto-refresh, error mapping, and single-login concurrency — all unit-tested.
- README enables a clean Claude Desktop install; manual smoke test passes for `get_bookings` and `get_statistics`.
- No write/mutation tools exist anywhere in the codebase.

## Self-review notes

- **Spec coverage:** scope/read-only (no write tools anywhere — Task DoD); local stdio (Task 15 `mcp.run()`, Task 16 config); Python/FastMCP (Task 1); email+password→JWT with 401 refresh (Tasks 3–4); curated tools (Tasks 8–14); all 6 core + 5 recommended tools mapped (Tasks 8–14); output shaping (Task 5, used in list tools); error handling (Task 7 guard, used everywhere); install + testing (Tasks 1, 16); statistics password quirk (Task 6) and its open item surfaced (Task 13 note + Task 16 smoke). Optional tools (spec §5.3) intentionally deferred — not in v1 DoD.
- **Placeholders:** none — every code/command step is concrete.
- **Type/name consistency:** accessor `panorama()` (not `get_client`) avoids clash with the `get_client` tool; `PanoramaApiError(status, message)`, `pick(obj, keys)`, `paginated(items, total, page, page_size)`, `build_stats_params(date, now)` used consistently across tasks.
