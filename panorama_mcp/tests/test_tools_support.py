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
