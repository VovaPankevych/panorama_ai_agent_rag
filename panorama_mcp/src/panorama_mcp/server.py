import logging
from datetime import datetime
from typing import Any

import httpx
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.fastmcp import FastMCP

from .client import PanoramaApiError, PanoramaClient
from .config import get_settings
from .formatting import paginated, pick
from .statistics import build_stats_params


def _silence_credential_logging() -> None:
    """Stop httpx from logging request URLs.

    The Panorama login endpoint takes email/password as query parameters, so
    httpx's INFO-level "HTTP Request: ..." logs would write the credentials in
    cleartext to Claude Desktop's on-disk MCP logs. Raising the level for httpx
    and httpcore keeps request URLs out of all logs.
    """
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


_silence_credential_logging()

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
        data = await _get("/admin/api/v1/booking", params) or {}
        items = [pick(b, BOOKING_FIELDS) for b in data.get("bookings", [])]
        return paginated(items, data.get("totalCount", len(items)), page, page_size)

    return await _guarded(run())


@mcp.tool()
async def get_booking(booking_id: int) -> Any:
    """Full detail for one booking: hall, equipment, client, payment."""

    async def run():
        return await _get(f"/api/v1/booking/{booking_id}")

    return await _guarded(run())


@mcp.tool()
async def search_clients(query: str, page: int = 1, page_size: int = 20) -> Any:
    """Quick search clients by name or phone (minimum 3 characters)."""
    if len(query.strip()) < 3:
        return "Please provide at least 3 characters to search clients."

    async def run():
        params = {"quickSearch": query, "page": page, "pageSize": page_size}
        data = await _get("/admin/api/v1/booking/clients", params) or {}
        items = [pick(c, QUICK_CLIENT_FIELDS) for c in data.get("clients", [])]
        return {"items": items}

    return await _guarded(run())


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
        data = await _get("/admin/api/v1/clients", params) or {}
        items = [pick(c, FULL_CLIENT_FIELDS) for c in data.get("clients", [])]
        return paginated(items, data.get("totalCount", len(items)), page, page_size)

    return await _guarded(run())


@mcp.tool()
async def get_client(client_id: int) -> Any:
    """Detail for a single client by id."""

    async def run():
        return await _get(f"/admin/api/v1/booking/client/{client_id}")

    return await _guarded(run())


@mcp.tool()
async def get_statistics(date: str) -> Any:
    """Booking statistics for a date (yyyy-MM-dd): revenue, counts, per-hall breakdown."""

    async def run():
        params = build_stats_params(date, datetime.now())
        data = await _get("/api/v1/booking/statistics", params)
        if data is None:
            return (
                "The statistics endpoint returned no JSON (it may only support the HTML "
                "view). This needs verification against the live API."
            )
        return data

    return await _guarded(run())


@mcp.tool()
async def get_halls() -> Any:
    """List all halls (id, name, capacity, description)."""

    async def run():
        return await _get("/api/v1/halls")

    return await _guarded(run())


@mcp.tool()
async def get_available_slots(hall_id: int, date: str) -> Any:
    """Available time slots for *hall_id* on *date* (yyyy-MM-dd)."""

    async def run():
        return await _get(f"/api/v1/halls/{hall_id}/slots", {"date": date})

    return await _guarded(run())


@mcp.tool()
async def get_available_dates(hall_id: int) -> Any:
    """Dates with at least one available slot for *hall_id*."""

    async def run():
        return await _get(f"/api/v1/halls/{hall_id}/dates")

    return await _guarded(run())


@mcp.tool()
async def get_equipment(
    start_date: str,
    end_date: str,
    booking_id: int | None = None,
) -> Any:
    """Equipment available between *start_date* and *end_date* (yyyy-MM-dd)."""

    async def run():
        return await _get(
            "/api/v1/booking/equipment/available",
            {"startDate": start_date, "endDate": end_date, "bookingId": booking_id},
        )

    return await _guarded(run())


@mcp.tool()
async def get_booking_comments(date: str) -> Any:
    """Admin comments for bookings on *date* (yyyy-MM-dd)."""

    async def run():
        return await _get(
            "/admin/api/v1/booking/comments", {"date": date}
        )

    return await _guarded(run())
