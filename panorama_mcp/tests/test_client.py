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
