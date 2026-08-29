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


async def test_get_booking_uses_detail_endpoint(monkeypatch):
    fake = FakeClient(response={"bookingId": 42, "totalPrice": 500})
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.get_booking(booking_id=42)

    assert fake.calls[0][0] == "/api/v1/booking/42"
    assert result == {"bookingId": 42, "totalPrice": 500}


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
    assert result["page"] == 2
    assert result["page_size"] == 10
    assert result["items"] == [{"id": 1, "name": "Ann", "balance": 50}]


async def test_get_client_uses_client_detail_endpoint(monkeypatch):
    fake = FakeClient(response={"id": 7, "name": "Ihor"})
    monkeypatch.setattr(server, "panorama", lambda: fake)

    result = await server.get_client(client_id=7)

    assert fake.calls[0][0] == "/admin/api/v1/booking/client/7"
    assert result == {"id": 7, "name": "Ihor"}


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
    assert isinstance(result, str)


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
