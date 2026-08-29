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


async def test_authorize_redirects_to_login():
    p = PanoramaOAuthProvider(KEY)
    import panorama_mcp.config as cfg
    cfg.get_settings.cache_clear()
    import os
    os.environ["PANORAMA_SEALING_KEY"] = KEY
    os.environ["PANORAMA_PUBLIC_BASE_URL"] = "https://x.test"
    client = _client()
    params = AuthorizationParams(
        state="xyz", scopes=None, code_challenge="CHAL",
        redirect_uri=AnyUrl("http://localhost:33418/callback"),
        redirect_uri_provided_explicitly=True, resource=None,
    )
    url = await p.authorize(client, params)
    assert url.startswith("https://x.test/login?")
    assert "code_challenge=CHAL" in url
    assert "client_id=" in url


async def test_authorize_with_jwt_returns_redirect_with_code_and_state():
    p = PanoramaOAuthProvider(KEY)
    client = _client()
    params = AuthorizationParams(
        state="xyz", scopes=None, code_challenge="CHAL",
        redirect_uri=AnyUrl("http://localhost:33418/callback"),
        redirect_uri_provided_explicitly=True, resource=None,
    )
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
    # Extract the code the way a real client does: parse the query string, which
    # URL-decodes values (the SDK's token endpoint receives it form-decoded too).
    from urllib.parse import urlparse, parse_qs

    code_str = parse_qs(urlparse(url).query)["code"][0]
    code_obj = await p.load_authorization_code(client, code_str)
    assert code_obj is not None
    assert code_obj.code_challenge == "CHAL"
    token = await p.exchange_authorization_code(client, code_obj)
    assert token.access_token
    at = await p.load_access_token(token.access_token)
    assert at is not None
    assert at.claims["panorama_jwt"] == "JWTX"
    assert at.subject == "a@b.c"


async def test_load_authorization_code_rejects_garbage():
    p = PanoramaOAuthProvider(KEY)
    client = _client()
    assert await p.load_authorization_code(client, "garbage") is None


async def test_load_access_token_rejects_garbage():
    p = PanoramaOAuthProvider(KEY)
    assert await p.load_access_token("nope") is None
