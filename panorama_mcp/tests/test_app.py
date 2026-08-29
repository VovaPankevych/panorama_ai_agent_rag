import httpx
import respx
from starlette.testclient import TestClient

import panorama_mcp.app as appmod
from panorama_mcp.sealing import generate_key


def _client(monkeypatch):
    monkeypatch.setenv("PANORAMA_SEALING_KEY", generate_key())
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://x.test")
    monkeypatch.setenv("PANORAMA_BASE_URL", "https://api.test")
    monkeypatch.setenv("PANORAMA_EMAIL", "")
    monkeypatch.setenv("PANORAMA_PASSWORD", "")
    from panorama_mcp.config import get_settings
    get_settings.cache_clear()
    return TestClient(appmod.build_app())


def test_authorization_server_metadata_served(monkeypatch):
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
    from panorama_mcp.oauth import make_client_id
    from panorama_mcp.config import get_settings
    cid = make_client_id(["http://localhost:1/cb"], get_settings().sealing_key)
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(401, text="bad")
        )
        r = c.post("/login", data={
            "email": "a@b.c", "password": "wrong",
            "state": "S", "code_challenge": "C",
            "redirect_uri": "http://localhost:1/cb", "client_id": cid,
        })
    assert r.status_code == 200
    assert "Invalid email or password" in r.text


def test_login_post_good_credentials_redirects_with_code(monkeypatch):
    c = _client(monkeypatch)
    from panorama_mcp.oauth import make_client_id
    from panorama_mcp.config import get_settings
    cid = make_client_id(["http://localhost:1/cb"], get_settings().sealing_key)
    with respx.mock:
        respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "JWTOK"})
        )
        r = c.post("/login", data={
            "email": "a@b.c", "password": "right",
            "state": "S", "code_challenge": "CHAL",
            "redirect_uri": "http://localhost:1/cb", "client_id": cid,
        }, follow_redirects=False)
    assert r.status_code in (302, 307)
    loc = r.headers["location"]
    assert loc.startswith("http://localhost:1/cb?")
    assert "code=" in loc and "state=S" in loc


def test_login_post_rejects_unregistered_redirect_uri(monkeypatch):
    # Open-redirect / auth-code-theft guard (RFC 6749 §10.6): a /login POST whose
    # redirect_uri is not registered for the client must be rejected with 400 and
    # must NOT redirect the auth code anywhere — and credentials must NOT even be
    # checked (the panorama login endpoint must never be called).
    c = _client(monkeypatch)
    from panorama_mcp.oauth import make_client_id
    from panorama_mcp.config import get_settings
    cid = make_client_id(["http://localhost:1/cb"], get_settings().sealing_key)
    with respx.mock:
        login_route = respx.post("https://api.test/api/v1/user/login").mock(
            return_value=httpx.Response(200, json={"jwtToken": "JWTOK"})
        )
        r = c.post("/login", data={
            "email": "a@b.c", "password": "right",
            "state": "S", "code_challenge": "CHAL",
            "redirect_uri": "https://evil.example.com/steal", "client_id": cid,
        }, follow_redirects=False)
    assert r.status_code == 400
    # The auth code must NOT be redirected to the attacker: no Location header at all.
    assert "location" not in {k.lower() for k in r.headers}
    # No authorization code is emitted anywhere in the response body.
    assert "code=" not in r.text
    assert not login_route.called  # creds never validated → password not exposed
    # (The rejected redirect_uri IS echoed back into the re-rendered form as a
    #  hidden input — HTML-escaped — which is harmless; the guard is that it is
    #  never used as an actual redirect target.)


def test_mcp_endpoint_rejects_unauthenticated_with_401(monkeypatch):
    # The /mcp endpoint must require auth. With the deployment host allowed by
    # transport security, an unauthenticated call should reach the auth layer and
    # return 401 (NOT 421 Misdirected Request from host validation).
    monkeypatch.setenv("PANORAMA_SEALING_KEY", generate_key())
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://panorama-mcp.vercel.app")
    monkeypatch.setenv("PANORAMA_BASE_URL", "https://api.test")
    from panorama_mcp.config import get_settings
    get_settings.cache_clear()
    # TestClient base_url sets the Host header to the deployment host.
    with TestClient(appmod.build_app(), base_url="https://panorama-mcp.vercel.app") as c:
        r = c.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
    assert r.status_code == 401, f"expected 401, got {r.status_code}"


def test_mcp_endpoint_rejects_bogus_token_with_401(monkeypatch):
    monkeypatch.setenv("PANORAMA_SEALING_KEY", generate_key())
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://panorama-mcp.vercel.app")
    monkeypatch.setenv("PANORAMA_BASE_URL", "https://api.test")
    from panorama_mcp.config import get_settings
    get_settings.cache_clear()
    with TestClient(appmod.build_app(), base_url="https://panorama-mcp.vercel.app") as c:
        r = c.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream",
                     "Authorization": "Bearer pat_garbage"},
        )
    assert r.status_code == 401, f"expected 401, got {r.status_code}"


def test_vercel_entrypoint_exposes_app(monkeypatch):
    monkeypatch.setenv("PANORAMA_SEALING_KEY", generate_key())
    monkeypatch.setenv("PANORAMA_PUBLIC_BASE_URL", "https://panorama-mcp.vercel.app")
    from panorama_mcp.config import get_settings
    get_settings.cache_clear()
    import importlib
    import api.index as idx
    importlib.reload(idx)
    assert idx.app is not None
