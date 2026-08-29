import logging

import panorama_mcp.server as server
from panorama_mcp.client import PanoramaApiError


def test_credential_logging_is_silenced():
    # Reset to a noisy level, then confirm the guard raises it so request
    # URLs (which carry login credentials as query params) are never logged.
    logging.getLogger("httpx").setLevel(logging.INFO)
    logging.getLogger("httpcore").setLevel(logging.INFO)
    server._silence_credential_logging()
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING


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
