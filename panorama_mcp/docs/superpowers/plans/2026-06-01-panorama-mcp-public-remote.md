# Panorama Studio Public Remote MCP Server — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert the local read-only Panorama MCP server into a public, stateless, multi-tenant remote MCP server that Claude browser/mobile/desktop connect to, where each studio-owner friend logs in with their own panorama credentials via an OAuth 2.1 flow we own and the panorama JWT is sealed into the OAuth token.

**Architecture:** We implement the MCP Python SDK's `OAuthAuthorizationServerProvider` interface. The server stores NOTHING: OAuth client metadata is sealed into the `client_id`, the friend's panorama JWT (validated live at login) is sealed into the authorization `code`, then re-sealed into the access token Claude holds. Each tool reads the per-request access token via `get_access_token()` and calls panorama as that friend. `FastMCP.streamable_http_app()` is an ASGI app served by Vercel from `api/index.py`.

**Tech Stack:** Python ≥3.10, `mcp[cli]` 1.27.2 (FastMCP + built-in OAuth server), `httpx`, `cryptography` (Fernet AEAD, already installed v48), `pydantic`/`pydantic-settings`, Starlette (transitive via mcp). Hosted on Vercel (native Python ASGI). Tests: `pytest`, `pytest-asyncio`, `respx`.

**Spec:** [docs/superpowers/specs/2026-06-01-panorama-mcp-public-remote-design.md](../specs/2026-06-01-panorama-mcp-public-remote-design.md) · **Branch:** `feat/mcp-server`

---

## Verified SDK facts (confirmed against installed mcp 1.27.2 — do not re-guess)

- `FastMCP(__init__)` accepts `auth_server_provider`, `auth` (AuthSettings), `stateless_http`, `json_response`, `streamable_http_path` (default `/mcp`). Has `.streamable_http_app()`, `.custom_route()`, `.settings`.
- `OAuthAuthorizationServerProvider` abstract methods (exact signatures):
  - `async get_client(client_id: str) -> OAuthClientInformationFull | None`
  - `async register_client(client_info: OAuthClientInformationFull) -> None`
  - `async authorize(client: OAuthClientInformationFull, params: AuthorizationParams) -> str` (returns a redirect URL)
  - `async load_authorization_code(client, authorization_code: str) -> AuthorizationCode | None`
  - `async exchange_authorization_code(client, authorization_code: AuthorizationCode) -> OAuthToken`
  - `async load_refresh_token(client, refresh_token: str) -> RefreshToken | None`
  - `async exchange_refresh_token(client, refresh_token, scopes) -> OAuthToken`
  - `async load_access_token(token: str) -> AccessToken | None`
  - `async revoke_token(token) -> None`
- `AuthorizationParams` fields: `state: str|None`, `scopes: list[str]|None`, `code_challenge: str`, `redirect_uri: AnyUrl`, `redirect_uri_provided_explicitly: bool`, `resource: str|None`.
- `AuthorizationCode` fields: `code, scopes, expires_at: float, client_id, code_challenge, redirect_uri: AnyUrl, redirect_uri_provided_explicitly: bool, resource, subject`.
- `AccessToken` fields: `token, client_id, scopes, expires_at: int|None, resource, subject, claims: dict|None`. **We stash the panorama JWT in `claims["panorama_jwt"]`.**
- `OAuthToken` (return of exchange) has `access_token`, `token_type="bearer"`, `expires_in`, `refresh_token`, `scope`.
- `AuthSettings(issuer_url, resource_server_url, client_registration_options, revocation_options, required_scopes, service_documentation_url)`. The SDK auto-mounts `/authorize`, `/token`, `/register`, `/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource`. **The SDK's token handler verifies PKCE itself** (`hashlib.sha256(code_verifier) == auth_code.code_challenge`) — our provider does NOT verify PKCE.
- The SDK's authorize handler calls `get_client()` then `client.validate_redirect_uri(...)`, then calls our `authorize()`. The register handler generates its own `client_id` via `uuid4()` BEFORE calling `register_client()` — we override this by making registration optional and using a sealed-metadata `client_id` for the manual path (see Task 6).
- `from mcp.server.auth.middleware.auth_context import get_access_token` → `get_access_token() -> AccessToken | None` (reads a contextvar; call inside tools).
- `construct_redirect_uri(base, **params)` helper exists in `mcp.server.auth.provider`.
- Vercel serves a Python ASGI app exported as `app` from `api/index.py`; deps from `requirements.txt`; set Python version in `vercel.json`.

---

## File structure

| File | New/Changed | Responsibility |
|---|---|---|
| `src/panorama_mcp/config.py` | modify | Add `sealing_key`, `public_base_url`; make `email`/`password` optional. |
| `src/panorama_mcp/client.py` | modify | Add `login_and_return_jwt(email, password)`; add `get_with_token(path, params, token)` for per-request calls. |
| `src/panorama_mcp/sealing.py` | new | `seal(data: dict, key) -> str` / `unseal(token, key) -> dict` (Fernet AEAD); raises `SealError` on tamper. |
| `src/panorama_mcp/oauth.py` | new | `PanoramaOAuthProvider(OAuthAuthorizationServerProvider)` — stateless via sealing. |
| `src/panorama_mcp/login_page.py` | new | `render_login(action, hidden: dict, error: str|None) -> str` — mobile-responsive HTML. |
| `src/panorama_mcp/server.py` | modify | Build `FastMCP` with auth; tools read per-request JWT via `get_access_token()`; keep local-stdio fallback path. |
| `src/panorama_mcp/app.py` | new | Build the ASGI app: `streamable_http_app()` + custom `/login` route; expose `app`. |
| `api/index.py` | new | Vercel entrypoint: `from panorama_mcp.app import app`. |
| `vercel.json` | new | Route all paths to the Python function; pin Python 3.12. |
| `requirements.txt` | new | Runtime deps for Vercel. |
| `tests/test_sealing.py`, `tests/test_oauth.py`, `tests/test_login_page.py`, `tests/test_app.py`, `tests/test_client.py` (extend), `tests/test_tools_core.py` (extend) | new/extend | Cover all new units. |

**Statelessness invariant (the heart of the design):** no module-level dict of clients/codes/tokens. `client_id` = sealed client metadata; auth `code` = sealed dict carrying the panorama JWT + PKCE challenge + redirect; access token = sealed dict carrying the panorama JWT. Every restart/instance can decode them with `SEALING_KEY`.

---

## Task 1: Config — sealing key, public URL, optional creds

**Files:**
- Modify: `src/panorama_mcp/config.py`
- Test: `tests/test_config.py` (append)

- [ ] **Step 1: Append failing tests to `tests/test_config.py`**

```python
def test_optional_panorama_creds_and_new_fields(monkeypatch):
    monkeypatch.delenv("PANORAMA_EMAIL", raising=False)
    monkeypatch.delenv("PANORAMA_PASSWORD", raising=False)
    monkeypatch.setenv("PANORAMA_SEALING_KEY", "k" * 43 + "=")
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://x.vercel.app")
    s = Settings(_env_file=None)
    assert s.email is None
    assert s.password is None
    assert s.sealing_key == "k" * 43 + "="
    assert s.public_base_url == "https://x.vercel.app"
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_config.py -q`
Expected: FAIL — `ValidationError` (email/password still required) or `AttributeError` for `sealing_key`.

- [ ] **Step 3: Edit `src/panorama_mcp/config.py`**

Replace the class body fields with:
```python
    base_url: str = "https://api.panorama-studio.com.ua"
    email: str | None = None
    password: str | None = None
    timeout: float = 30.0
    sealing_key: str | None = None
    public_base_url: str | None = None
```

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_config.py -q`
Expected: PASS (existing config tests that set email/password still pass; new test passes).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/config.py tests/test_config.py
git commit -m "feat: config supports sealing key, public url, optional creds"
```

---

## Task 2: Sealing — AEAD seal/unseal

**Files:**
- Create: `src/panorama_mcp/sealing.py`
- Test: `tests/test_sealing.py`

- [ ] **Step 1: Write the failing test**

`tests/test_sealing.py`:
```python
import time

import pytest

from panorama_mcp.sealing import SealError, generate_key, seal, unseal


KEY = generate_key()


def test_round_trip():
    token = seal({"jwt": "abc", "n": 1}, KEY)
    assert unseal(token, KEY) == {"jwt": "abc", "n": 1}


def test_tamper_is_rejected():
    token = seal({"jwt": "abc"}, KEY)
    with pytest.raises(SealError):
        unseal(token[:-2] + ("AA" if token[-2:] != "AA" else "BB"), KEY)


def test_wrong_key_is_rejected():
    token = seal({"jwt": "abc"}, KEY)
    with pytest.raises(SealError):
        unseal(token, generate_key())


def test_ttl_expiry_is_enforced():
    token = seal({"jwt": "abc"}, KEY)
    # Fernet uses integer-second timestamps and rejects when `timestamp + ttl < now`.
    # Sleep past one full second so the token is genuinely older than a 0s window,
    # then assert ttl=0 rejects it.
    time.sleep(1.2)
    with pytest.raises(SealError):
        unseal(token, KEY, ttl=0)
    # The same token still unseals when no ttl is enforced.
    assert unseal(token, KEY) == {"jwt": "abc"}
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_sealing.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.sealing'`.

- [ ] **Step 3: Write `src/panorama_mcp/sealing.py`**

```python
import json

from cryptography.fernet import Fernet, InvalidToken


class SealError(Exception):
    """Raised when a sealed token is invalid, tampered, expired, or uses the wrong key."""


def generate_key() -> str:
    """Generate a new urlsafe base64 Fernet key (store as PANORAMA_SEALING_KEY)."""
    return Fernet.generate_key().decode()


def seal(data: dict, key: str) -> str:
    """Encrypt a JSON-serializable dict into an opaque urlsafe token."""
    f = Fernet(key.encode())
    return f.encrypt(json.dumps(data).encode()).decode()


def unseal(token: str, key: str, ttl: int | None = None) -> dict:
    """Decrypt a sealed token back to its dict. Raises SealError on any failure.

    ttl (seconds), if given, rejects tokens older than ttl based on Fernet's
    embedded timestamp.
    """
    f = Fernet(key.encode())
    try:
        raw = f.decrypt(token.encode(), ttl=ttl)
    except (InvalidToken, ValueError, TypeError) as e:
        raise SealError(str(e)) from e
    return json.loads(raw)
```

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_sealing.py -q`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/sealing.py tests/test_sealing.py
git commit -m "feat: AEAD seal/unseal helpers"
```

---

## Task 3: Client — live login + per-request GET

**Files:**
- Modify: `src/panorama_mcp/client.py`
- Test: `tests/test_client.py` (append)

- [ ] **Step 1: Append failing tests to `tests/test_client.py`**

```python
async def test_login_and_return_jwt_returns_token():
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "JWT123"})
        )
        client = PanoramaClient(_settings())
        jwt = await client.login_and_return_jwt("a@b.c", "pw")
        await client.aclose()
    assert jwt == "JWT123"


async def test_login_and_return_jwt_bad_creds_raises():
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(401, text="bad")
        )
        client = PanoramaClient(_settings())
        with pytest.raises(PanoramaApiError):
            await client.login_and_return_jwt("a@b.c", "wrong")
        await client.aclose()


async def test_get_with_token_sends_supplied_bearer():
    with respx.mock:
        route = respx.get("https://api.test/admin/api/v1/booking").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        client = PanoramaClient(_settings())
        data = await client.get_with_token("/admin/api/v1/booking", {"page": 1}, "TOK")
        await client.aclose()
    assert data == {"ok": True}
    assert route.calls[0].request.headers["Authorization"] == "Bearer TOK"
    assert "page=1" in str(route.calls[0].request.url)
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_client.py -q`
Expected: FAIL — `AttributeError: 'PanoramaClient' object has no attribute 'login_and_return_jwt'`.

- [ ] **Step 3: Add two methods to `PanoramaClient` in `src/panorama_mcp/client.py`**

Insert after the existing `_perform_login` method (keep everything else unchanged):
```python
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
```

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_client.py -q`
Expected: PASS (existing 6 + 3 new = 9).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/client.py tests/test_client.py
git commit -m "feat: client live-login and per-tenant GET"
```

---

## Task 4: Login page — mobile-responsive HTML

**Files:**
- Create: `src/panorama_mcp/login_page.py`
- Test: `tests/test_login_page.py`

- [ ] **Step 1: Write the failing test**

`tests/test_login_page.py`:
```python
from panorama_mcp.login_page import render_login


def test_login_page_is_mobile_responsive_and_has_fields():
    html = render_login(action="/login", hidden={"state": "S&1", "code": "C"}, error=None)
    # mobile responsiveness
    assert 'name="viewport"' in html and "width=device-width" in html
    assert "@media" in html or "max-width" in html  # responsive layout
    # self-contained (no external assets)
    assert "http://" not in html and "cdn" not in html.lower()
    # required inputs with mobile-friendly attributes
    assert 'type="email"' in html and 'inputmode="email"' in html
    assert 'type="password"' in html and 'autocomplete="current-password"' in html
    # form posts to the action
    assert 'action="/login"' in html and 'method="post"' in html.lower()
    # hidden params are passed through, HTML-escaped (& -> &amp;)
    assert 'name="state"' in html and "S&amp;1" in html
    assert "S&1" not in html  # raw ampersand must be escaped


def test_login_page_shows_error_when_present():
    html = render_login(action="/login", hidden={}, error="Invalid email or password")
    assert "Invalid email or password" in html


def test_login_page_escapes_error():
    html = render_login(action="/login", hidden={}, error="<script>x</script>")
    assert "<script>x</script>" not in html
    assert "&lt;script&gt;" in html
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_login_page.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.login_page'`.

- [ ] **Step 3: Write `src/panorama_mcp/login_page.py`**

```python
from html import escape


def render_login(action: str, hidden: dict, error: str | None = None) -> str:
    """Render a self-contained, mobile-responsive panorama login page.

    `hidden` keys/values are echoed as hidden inputs (e.g. OAuth state/redirect),
    HTML-escaped. `error`, if given, is shown above the form (escaped).
    """
    hidden_inputs = "".join(
        f'<input type="hidden" name="{escape(k)}" value="{escape(str(v))}">'
        for k, v in hidden.items()
    )
    error_html = (
        f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in — Panorama Studio</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; min-height: 100vh; display: flex; align-items: center;
    justify-content: center; padding: 16px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #f5f5f7; color: #1d1d1f;
  }}
  .card {{
    width: 100%; max-width: 360px; background: #fff; border-radius: 14px;
    padding: 28px 24px; box-shadow: 0 4px 24px rgba(0,0,0,.08);
  }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  p.sub {{ margin: 0 0 20px; font-size: 14px; opacity: .7; }}
  label {{ display: block; font-size: 14px; margin: 14px 0 6px; }}
  input[type=email], input[type=password] {{
    width: 100%; font-size: 16px; padding: 12px 14px; border: 1px solid #c7c7cc;
    border-radius: 10px; min-height: 44px; background: #fff; color: #1d1d1f;
  }}
  button {{
    width: 100%; margin-top: 22px; font-size: 16px; font-weight: 600;
    padding: 14px; min-height: 48px; border: 0; border-radius: 10px;
    background: #0071e3; color: #fff; cursor: pointer;
  }}
  .error {{
    background: #ffe5e5; color: #b00020; padding: 10px 12px; border-radius: 8px;
    font-size: 14px; margin: 0 0 12px;
  }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #000; color: #f5f5f7; }}
    .card {{ background: #1c1c1e; box-shadow: none; }}
    input[type=email], input[type=password] {{ background: #2c2c2e; color: #f5f5f7; border-color: #3a3a3c; }}
  }}
</style>
</head>
<body>
  <main class="card">
    <h1>Sign in to your studio</h1>
    <p class="sub">Use your Panorama Studio admin login.</p>
    {error_html}
    <form action="{escape(action)}" method="post">
      {hidden_inputs}
      <label for="email">Email</label>
      <input id="email" name="email" type="email" inputmode="email"
             autocomplete="username" required autofocus>
      <label for="password">Password</label>
      <input id="password" name="password" type="password"
             autocomplete="current-password" required>
      <button type="submit">Sign in</button>
    </form>
  </main>
</body>
</html>"""
```

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_login_page.py -q`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/login_page.py tests/test_login_page.py
git commit -m "feat: mobile-responsive login page"
```

---

## Task 5: OAuth provider — client + authorize

**Files:**
- Create: `src/panorama_mcp/oauth.py`
- Test: `tests/test_oauth.py`

**Design of statelessness:** `register_client` is a no-op (we don't persist). `get_client(client_id)` tries to `unseal` the client_id as sealed metadata; if that succeeds it returns the described client; the manual-client path issues such sealed client_ids (Task 6). `authorize()` seals the panorama JWT (already validated on the login page, see Task 7) together with PKCE/redirect into the `code`, and returns a redirect URL to the client's `redirect_uri` with `?code=…&state=…`.

- [ ] **Step 1: Write the failing test**

`tests/test_oauth.py`:
```python
import time

import pytest
from pydantic import AnyUrl

from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull

from panorama_mcp.oauth import PanoramaOAuthProvider, make_client_id
from panorama_mcp.sealing import generate_key

KEY = generate_key()


def _client():
    cid = make_client_id(["http://localhost:33418/callback"], KEY)
    return OAuthClientInformationFull(
        client_id=cid,
        redirect_uris=[AnyUrl("http://localhost:33418/callback")],
        token_endpoint_auth_method="none",
        grant_types=["authorization_code"],
        response_types=["code"],
    )


async def test_get_client_unseals_sealed_client_id():
    p = PanoramaOAuthProvider(KEY)
    cid = make_client_id(["http://localhost:1/cb"], KEY)
    info = await p.get_client(cid)
    assert info is not None
    assert str(info.redirect_uris[0]) == "http://localhost:1/cb"


async def test_get_client_returns_none_for_garbage():
    p = PanoramaOAuthProvider(KEY)
    assert await p.get_client("not-a-sealed-id") is None


async def test_authorize_returns_redirect_with_code_and_state():
    p = PanoramaOAuthProvider(KEY)
    client = _client()
    params = AuthorizationParams(
        state="xyz", scopes=None, code_challenge="CHAL",
        redirect_uri=AnyUrl("http://localhost:33418/callback"),
        redirect_uri_provided_explicitly=True, resource=None,
    )
    # the login step stashes the validated jwt on params via our extension attr
    url = await p.authorize_with_jwt(client, params, panorama_jwt="JWT", subject="a@b.c")
    assert url.startswith("http://localhost:33418/callback?")
    assert "code=" in url and "state=xyz" in url


async def test_load_and_exchange_authorization_code_round_trip():
    p = PanoramaOAuthProvider(KEY)
    client = _client()
    params = AuthorizationParams(
        state="s", scopes=None, code_challenge="CHAL",
        redirect_uri=AnyUrl("http://localhost:33418/callback"),
        redirect_uri_provided_explicitly=True, resource=None,
    )
    url = await p.authorize_with_jwt(client, params, panorama_jwt="JWTX", subject="a@b.c")
    code_str = url.split("code=")[1].split("&")[0]
    code_obj = await p.load_authorization_code(client, code_str)
    assert code_obj is not None
    assert code_obj.code_challenge == "CHAL"
    token = await p.exchange_authorization_code(client, code_obj)
    assert token.access_token  # sealed access token
    # the access token unseals to recover the panorama jwt
    at = await p.load_access_token(token.access_token)
    assert at is not None
    assert at.claims["panorama_jwt"] == "JWTX"
    assert at.subject == "a@b.c"


async def test_load_authorization_code_rejects_tampered():
    p = PanoramaOAuthProvider(KEY)
    client = _client()
    assert await p.load_authorization_code(client, "garbage") is None
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_oauth.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.oauth'`.

- [ ] **Step 3: Write `src/panorama_mcp/oauth.py`**

```python
import time

from pydantic import AnyUrl

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from .sealing import SealError, seal, unseal

CODE_TTL = 60  # seconds; authorization codes are single-use & short-lived
JWT_TTL = 75 * 3600  # panorama JWT lifetime ceiling (~75h)


def make_client_id(redirect_uris: list[str], key: str) -> str:
    """Issue a manual OAuth client_id that self-describes its redirect URIs (stateless)."""
    return "pmc_" + seal({"redirect_uris": redirect_uris}, key)


class PanoramaOAuthProvider(OAuthAuthorizationServerProvider):
    """Stateless OAuth provider: all state is sealed into ids/codes/tokens."""

    def __init__(self, sealing_key: str):
        self._key = sealing_key

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if not client_id.startswith("pmc_"):
            return None
        try:
            meta = unseal(client_id[4:], self._key)
        except SealError:
            return None
        return OAuthClientInformationFull(
            client_id=client_id,
            redirect_uris=[AnyUrl(u) for u in meta["redirect_uris"]],
            token_endpoint_auth_method="none",
            grant_types=["authorization_code"],
            response_types=["code"],
        )

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # DCR fallback: nothing to persist. The SDK already assigned a client_id;
        # we re-wrap it so get_client can later reconstruct it statelessly.
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        client_info.client_id = make_client_id(uris, self._key)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        # Not used directly: the login route calls authorize_with_jwt after
        # validating credentials. Kept for interface completeness.
        raise NotImplementedError("login flow uses authorize_with_jwt")

    async def authorize_with_jwt(
        self, client: OAuthClientInformationFull, params: AuthorizationParams,
        panorama_jwt: str, subject: str,
    ) -> str:
        code_payload = {
            "client_id": client.client_id,
            "code_challenge": params.code_challenge,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "scopes": params.scopes or [],
            "panorama_jwt": panorama_jwt,
            "subject": subject,
        }
        code = "pac_" + seal(code_payload, self._key)
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        if not authorization_code.startswith("pac_"):
            return None
        try:
            d = unseal(authorization_code[4:], self._key, ttl=CODE_TTL)
        except SealError:
            return None
        if d["client_id"] != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=d["scopes"],
            expires_at=time.time() + CODE_TTL,
            client_id=d["client_id"],
            code_challenge=d["code_challenge"],
            redirect_uri=AnyUrl(d["redirect_uri"]),
            redirect_uri_provided_explicitly=d["redirect_uri_provided_explicitly"],
            resource=None,
            subject=d["subject"],
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        # Recover the panorama jwt that was sealed into the code, re-seal into access token.
        d = unseal(authorization_code.code[4:], self._key, ttl=CODE_TTL)
        access_payload = {
            "panorama_jwt": d["panorama_jwt"],
            "subject": d["subject"],
            "client_id": client.client_id,
        }
        access_token = "pat_" + seal(access_payload, self._key)
        return OAuthToken(
            access_token=access_token,
            token_type="bearer",
            expires_in=JWT_TTL,
            scope=None,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        if not token.startswith("pat_"):
            return None
        try:
            d = unseal(token[4:], self._key, ttl=JWT_TTL)
        except SealError:
            return None
        return AccessToken(
            token=token,
            client_id=d["client_id"],
            scopes=[],
            expires_at=None,
            resource=None,
            subject=d["subject"],
            claims={"panorama_jwt": d["panorama_jwt"]},
        )

    async def load_refresh_token(self, client, refresh_token: str) -> RefreshToken | None:
        return None  # no refresh tokens; re-login on expiry

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        raise NotImplementedError("refresh tokens are not supported")

    async def revoke_token(self, token) -> None:
        return None  # stateless: nothing to revoke server-side
```

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_oauth.py -q`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/oauth.py tests/test_oauth.py
git commit -m "feat: stateless OAuth provider (sealed client/code/token)"
```

---

## Task 6: Tools read per-request JWT

**Files:**
- Modify: `src/panorama_mcp/server.py`
- Test: `tests/test_tools_core.py` (append)

**Approach:** Replace the singleton `panorama()` so that, when an access token is present in context, tools call panorama with that token via `get_with_token`. Keep the local-stdio singleton behavior as a fallback when there's no auth context (so the owner's local server keeps working and the existing 36 tests stay green).

- [ ] **Step 1: Append failing test to `tests/test_tools_core.py`**

```python
async def test_get_bookings_uses_per_request_jwt(monkeypatch):
    from mcp.server.auth.provider import AccessToken

    captured = {}

    class TenantClient:
        async def get_with_token(self, path, params, token):
            captured["path"] = path
            captured["token"] = token
            return {"bookings": [{"bookingId": 9, "hallName": "H"}], "totalCount": 1}

    monkeypatch.setattr(server, "_tenant_client", lambda: TenantClient())
    monkeypatch.setattr(
        server, "get_access_token",
        lambda: AccessToken(token="pat_x", client_id="c", scopes=[],
                            claims={"panorama_jwt": "JWT_TENANT"}),
    )

    result = await server.get_bookings(start_date="2026-06-01", end_date="2026-06-01")
    assert captured["path"] == "/admin/api/v1/booking"
    assert captured["token"] == "JWT_TENANT"
    assert result["items"] == [{"bookingId": 9, "hallName": "H"}]
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_tools_core.py -q`
Expected: FAIL — `AttributeError: module 'panorama_mcp.server' has no attribute '_tenant_client'` (and/or `get_access_token`).

- [ ] **Step 3: Edit `src/panorama_mcp/server.py`**

Add near the top imports:
```python
from mcp.server.auth.middleware.auth_context import get_access_token
```
Add helper functions after the existing `panorama()` definition:
```python
def _tenant_client() -> PanoramaClient:
    """A client for per-request tenant calls (separate from the local singleton)."""
    return PanoramaClient(get_settings())


async def _get(path: str, params: dict | None = None):
    """Fetch from panorama as the current tenant if authenticated, else the local singleton.

    Multi-tenant (remote): the panorama JWT is read from the access token's claims and
    used directly. Local stdio (owner): falls back to the email/password singleton.
    """
    token = get_access_token()
    if token is not None and token.claims and token.claims.get("panorama_jwt"):
        return await _tenant_client().get_with_token(path, params, token.claims["panorama_jwt"])
    return await panorama().get(path, params)
```
Then change every tool's data call from `await panorama().get(` to `await _get(`. There are 11 call sites (one per tool). For example `get_bookings` becomes:
```python
        data = await _get("/admin/api/v1/booking", params) or {}
```
Apply the same `panorama().get(` → `_get(` replacement in: `get_bookings`, `get_booking`, `search_clients`, `get_clients`, `get_client`, `get_statistics`, `get_halls`, `get_available_slots`, `get_available_dates`, `get_equipment`, `get_booking_comments`.

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest -q`
Expected: PASS — the new test passes AND all existing tool tests still pass (their `monkeypatch.setattr(server, "panorama", ...)` still works because, with no auth context, `get_access_token()` returns None and `_get` falls back to `panorama()`).

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/server.py tests/test_tools_core.py
git commit -m "feat: tools act per-tenant from access token, local fallback preserved"
```

---

## Task 7: ASGI app — auth wiring + login route

**Files:**
- Create: `src/panorama_mcp/app.py`
- Test: `tests/test_app.py`

**What this builds:** a function `build_app()` that constructs the `FastMCP` with `auth_server_provider=PanoramaOAuthProvider(...)` + `AuthSettings`, registers a custom `/login` route (GET renders the page; POST validates panorama creds, then calls `authorize_with_jwt` and redirects back to the SDK's authorize continuation), and returns the ASGI app. Module-level `app` is the Vercel target.

- [ ] **Step 1: Write the failing test**

`tests/test_app.py`:
```python
import httpx
import respx
from starlette.testclient import TestClient

import panorama_mcp.app as appmod
from panorama_mcp.sealing import generate_key


def _client(monkeypatch):
    monkeypatch.setenv("PANORAMA_SEALING_KEY", generate_key())
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://x.test")
    monkeypatch.setenv("PANORAMA_BASE_URL", "https://api.test")
    monkeypatch.setenv("PANORAMA_EMAIL", "")  # unset identity creds
    monkeypatch.setenv("PANORAMA_PASSWORD", "")
    from panorama_mcp.config import get_settings
    get_settings.cache_clear()
    return TestClient(appmod.build_app())


def test_protected_resource_metadata_served(monkeypatch):
    c = _client(monkeypatch)
    r = c.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200
    body = r.json()
    assert "authorization_endpoint" in body and "token_endpoint" in body


def test_login_get_renders_form(monkeypatch):
    c = _client(monkeypatch)
    r = c.get("/login", params={"state": "S", "code_challenge": "C",
                                "redirect_uri": "http://localhost:1/cb",
                                "client_id": "pmc_x"})
    assert r.status_code == 200
    assert "Sign in to your studio" in r.text
    assert 'type="password"' in r.text


def test_login_post_bad_credentials_reshows_form_with_error(monkeypatch):
    c = _client(monkeypatch)
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(401, text="bad")
        )
        r = c.post("/login", data={
            "email": "a@b.c", "password": "wrong",
            "state": "S", "code_challenge": "C",
            "redirect_uri": "http://localhost:1/cb", "client_id": "pmc_x",
        })
    assert r.status_code == 200
    assert "Invalid email or password" in r.text


def test_mcp_endpoint_requires_auth(monkeypatch):
    c = _client(monkeypatch)
    # No bearer token → streamable HTTP endpoint should reject (401).
    r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_app.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_mcp.app'`.

- [ ] **Step 3: Write `src/panorama_mcp/app.py`**

```python
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from mcp.server.auth.provider import AuthorizationParams
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions

from .client import PanoramaApiError, PanoramaClient
from .config import get_settings
from .login_page import render_login
from .oauth import PanoramaOAuthProvider
from .server import mcp


def build_app():
    settings = get_settings()
    if not settings.sealing_key or not settings.public_base_url:
        raise RuntimeError("PANORAMA_SEALING_KEY and PANORAMA_PUBLIC_BASE_URL are required")

    provider = PanoramaOAuthProvider(settings.sealing_key)

    # Configure FastMCP's built-in OAuth authorization server.
    mcp.settings.auth = AuthSettings(
        issuer_url=AnyHttpUrl(settings.public_base_url),
        resource_server_url=AnyHttpUrl(settings.public_base_url),
        client_registration_options=ClientRegistrationOptions(enabled=True),
    )
    mcp._auth_server_provider = provider  # provider used by the mounted auth routes
    mcp.settings.stateless_http = True

    async def login(request: Request):
        if request.method == "GET":
            q = dict(request.query_params)
            return HTMLResponse(render_login(action="/login", hidden=q, error=None))

        form = dict(await request.form())
        email = form.pop("email", "")
        password = form.pop("password", "")
        client_id = form.get("client_id", "")
        client = await provider.get_client(client_id)
        if client is None:
            return HTMLResponse(
                render_login(action="/login", hidden=form, error="Unknown client."),
                status_code=400,
            )

        pc = PanoramaClient(settings)
        try:
            jwt = await pc.login_and_return_jwt(email, password)
        except PanoramaApiError:
            return HTMLResponse(
                render_login(action="/login", hidden=form, error="Invalid email or password"),
            )
        finally:
            await pc.aclose()

        params = AuthorizationParams(
            state=form.get("state"),
            scopes=None,
            code_challenge=form["code_challenge"],
            redirect_uri=form["redirect_uri"],
            redirect_uri_provided_explicitly=True,
            resource=None,
        )
        redirect_url = await provider.authorize_with_jwt(
            client, params, panorama_jwt=jwt, subject=email
        )
        return RedirectResponse(redirect_url, status_code=302)

    app = mcp.streamable_http_app()
    app.add_route("/login", login, methods=["GET", "POST"])
    return app


app = None
try:
    app = build_app()
except Exception:
    # Allow import without env (e.g. unit tests build their own via build_app()).
    app = None
```

**Note for implementer:** the SDK's default `/authorize` handler renders nothing — it expects the provider's `authorize()` to return a redirect. Because we need a credential-collection step, we redirect the user to `/login` instead. To make Claude's `/authorize` request land on our login page, set the provider's `authorize()` to return a redirect to `/login` carrying the OAuth params. **Adjust `oauth.py`'s `authorize()`** to:
```python
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        from urllib.parse import urlencode
        from .config import get_settings
        base = get_settings().public_base_url.rstrip("/")
        q = {
            "client_id": client.client_id,
            "redirect_uri": str(params.redirect_uri),
            "code_challenge": params.code_challenge,
            "state": params.state or "",
        }
        return f"{base}/login?{urlencode(q)}"
```
(Replace the earlier `raise NotImplementedError` body with the above. Add a test for it in `tests/test_oauth.py`: assert it returns a `…/login?…` URL containing `client_id` and `code_challenge`.)

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_app.py tests/test_oauth.py -q`
Expected: PASS. If the SDK attribute for the provider differs (e.g. it must be passed to `FastMCP(...)` at construction rather than set post-hoc), see the fallback below.

**Fallback if `mcp._auth_server_provider` post-hoc assignment doesn't wire the routes:** construct a fresh `FastMCP` inside `build_app()` with `auth_server_provider=provider, auth=<AuthSettings>, stateless_http=True`, then import and re-register the 11 tools by calling a `register_tools(mcp)` helper extracted in `server.py`. If you hit this, report it as a DONE_WITH_CONCERNS and the controller will split tool-registration into a helper. Do not guess silently.

- [ ] **Step 5: Commit**

```bash
git add src/panorama_mcp/app.py src/panorama_mcp/oauth.py tests/test_app.py tests/test_oauth.py
git commit -m "feat: ASGI app with OAuth login route and auth wiring"
```

---

## Task 8: Vercel deployment files

**Files:**
- Create: `api/index.py`, `vercel.json`, `requirements.txt`
- Test: `tests/test_app.py` (append a smoke import test)

- [ ] **Step 1: Append failing test**

```python
def test_vercel_entrypoint_exposes_app(monkeypatch):
    monkeypatch.setenv("PANORAMA_SEALING_KEY", generate_key())
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://x.test")
    from panorama_mcp.config import get_settings
    get_settings.cache_clear()
    import importlib
    import api.index as idx
    importlib.reload(idx)
    assert idx.app is not None
```

- [ ] **Step 2: Run to verify it fails**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_app.py::test_vercel_entrypoint_exposes_app -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'api'` or `api.index`.

- [ ] **Step 3: Create the deployment files**

`api/index.py`:
```python
from panorama_mcp.app import build_app

app = build_app()
```

`vercel.json`:
```json
{
  "functions": { "api/index.py": { "runtime": "python@3.12" } },
  "rewrites": [{ "source": "/(.*)", "destination": "/api/index" }]
}
```

`requirements.txt`:
```
mcp[cli]>=1.27.2
httpx>=0.27
pydantic>=2
pydantic-settings>=2
cryptography>=42
```

- [ ] **Step 4: Run to verify it passes**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest tests/test_app.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add api/index.py vercel.json requirements.txt tests/test_app.py
git commit -m "feat: Vercel deployment (ASGI entrypoint, routing, requirements)"
```

---

## Task 9: README — deploy + connect instructions

**Files:**
- Modify: `README.md` (append a section)

- [ ] **Step 1: Append to `README.md`**

````markdown
## Public remote server (multi-tenant, for other studio owners)

Deployed on Vercel; friends add it as a custom connector in Claude (browser, mobile, or desktop) and log in with **their own** Panorama Studio credentials. The server stores no passwords and no state.

### Deploy

1. Generate a sealing key:
   ```bash
   uv run python -c "from panorama_mcp.sealing import generate_key; print(generate_key())"
   ```
2. In Vercel, import this repo and set environment variables:
   - `PANORAMA_SEALING_KEY` = the generated key
   - `PANORAMA_PUBLIC_BASE_URL` = your deployment URL (e.g. `https://panorama-mcp.vercel.app`)
3. Deploy. The MCP endpoint is `https://<your-app>.vercel.app/mcp`.

### How a friend connects

1. In Claude → Settings → Connectors → Add custom connector.
2. URL: `https://<your-app>.vercel.app/mcp`
3. (Manual client) In Advanced settings, paste the client ID you issue them:
   ```bash
   uv run python -c "from panorama_mcp.oauth import make_client_id; import os; print(make_client_id(['https://claude.ai/api/mcp/auth_callback'], os.environ['PANORAMA_SEALING_KEY']))"
   ```
   (Or rely on automatic Dynamic Client Registration if their Claude plan supports it.)
4. Claude opens the login page → they enter their panorama email/password → done.
5. Sessions last ~3 days (panorama token lifetime); after that Claude prompts re-login.

### Rotating the key

Changing `PANORAMA_SEALING_KEY` invalidates all issued client IDs and active sessions; friends re-add the connector and log in again.
````

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs: public remote deploy + connect instructions"
```

---

## Task 10: Full suite + manual deployment smoke test

**Files:** none (verification only)

- [ ] **Step 1: Run the full unit suite**

Run: `export PATH="$HOME/.local/bin:$PATH" && uv run pytest -q`
Expected: PASS — existing 36 + new (~22) all green; no network calls.

- [ ] **Step 2: Confirm read-only is preserved**

Run: `grep -rnE "\.(post|put|delete|patch)\(" src/`
Expected: only the two login POSTs in `client.py` (`_perform_login`, `login_and_return_jwt`). No other mutations.

- [ ] **Step 3: Manual deployment smoke test (owner; real Vercel + real creds)**

Document results; do not automate:
1. Deploy to Vercel with the two env vars set.
2. `curl https://<app>.vercel.app/.well-known/oauth-authorization-server` → returns JSON metadata.
3. Add the connector in Claude **desktop**, **browser**, and **mobile**; complete the login on each.
4. On mobile, confirm the login page renders well at phone width (no horizontal scroll, large tap targets).
5. Run "show today's bookings" and "statistics for today" → returns that account's data.
6. Confirm a second studio owner sees only their own data (tenant isolation).

- [ ] **Step 4: Commit (if any doc updates result from the smoke test)**

```bash
git add -A
git commit -m "docs: record public deployment smoke test results"
```

---

## Definition of done

- All new units (`sealing`, `oauth`, `login_page`, `app`, client additions, per-tenant tools) implemented test-first.
- `uv run pytest -q` fully green; existing 36 tests still pass; no network in unit tests.
- Server is **stateless** (no module-level client/code/token storage) — verified by the sealed round-trip tests.
- Read-only preserved (only the two login POSTs exist).
- Mobile-responsive login page (viewport, ≥44px targets, 16px font, self-contained, escaped output) — unit-tested + manually verified at phone width.
- Vercel deploy files present; manual smoke test passes on browser + mobile + desktop with tenant isolation.

## Self-review notes

- **Spec coverage:** transport→remote streamable HTTP (Task 7 `streamable_http_app`); multi-tenant per-friend login (Tasks 5–7); no stored passwords / sealed JWT (Tasks 2, 5); we own OAuth (Task 5 provider + Task 7 AuthSettings); stateless on Vercel (sealed ids/codes/tokens — Task 5); Vercel hosting (Task 8); mobile-responsive login (Task 4, hard requirement, tested); read-only preserved (DoD + Task 10 grep); browser+mobile+desktop (Task 10 manual). Open items from spec §13 resolved: SDK provider interface verified (no `mcp-handler` needed — native ASGI); AEAD = Fernet; metadata auto-served by SDK.
- **Placeholders:** none — every step has concrete code/commands. The one flagged risk (post-hoc provider assignment) has an explicit fallback with a report-back instruction, not a silent guess.
- **Type/name consistency:** `make_client_id(redirect_uris, key)`, `seal(data, key)`/`unseal(token, key, ttl=)`, `PanoramaOAuthProvider(sealing_key)`, `authorize_with_jwt(client, params, panorama_jwt, subject)`, `get_with_token(path, params, token)`, `login_and_return_jwt(email, password)`, `render_login(action, hidden, error)`, `build_app()` used consistently across tasks. Access-token panorama JWT always at `claims["panorama_jwt"]`. Sealed-id prefixes consistent: `pmc_` (client), `pac_` (auth code), `pat_` (access token).
