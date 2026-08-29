# Panorama Studio MCP Server — Design Spec

- **Date:** 2026-06-01
- **Status:** Approved (design); pending implementation plan
- **Author:** vki + Claude

## 1. Purpose

A local, **read-only** MCP server that connects Claude Desktop to the Panorama Studio
admin API so the owner can query the business in plain language, e.g.:

- "Show me all bookings for today."
- "Find the client with phone 099…" / "Search clients named Olena."
- "Give me the booking statistics for 20.05."

The server runs on the owner's Mac over stdio, authenticates as an admin, and **never
modifies business data** (only `GET` endpoints are exposed as tools).

## 2. Confirmed decisions

| Decision | Choice |
|---|---|
| Tool scope | **Read-only** (queries only; no create/update/cancel/pay) |
| Deployment | **Local stdio server** added via `claude_desktop_config.json` |
| Language / runtime | **Python** (≥ 3.10) with the official MCP SDK (**FastMCP**) |
| API auth | **Admin email + password** → login → cached JWT, auto-refresh on 401 |
| Build approach | **Curated** hand-written tools over a thin API client (not OpenAPI auto-gen) |

## 3. Backend facts (from Swagger: `Panorama.Studio.API v1`)

- **Base URL:** `https://api.panorama-studio.com.ua`
- **Path prefixes:** admin/business data lives under `/admin/api/v1/...`; a few shared
  endpoints (halls, booking detail, equipment availability, statistics, login) are under
  `/api/v1/...`. The client uses the **full path** per endpoint (no global prefix assumption).
- **Auth:** `POST /api/v1/user/login?email=<email>&password=<password>` (credentials as
  **query params**, POST body empty) → returns a user object containing `jwtToken`. No
  captcha required. All authenticated calls send `Authorization: Bearer <jwtToken>`.
  On `401`, the web app clears the token and re-logs-in; we mirror that.
- **Statistics quirk:** `GET /api/v1/booking/statistics?date=<yyyy-MM-dd>&password=<pwd>&isHtml=<bool>`
  where `pwd = current_minute × 3` (a trivial time-based check copied from the web app:
  `new Date().getMinutes() * 3`). `isHtml=true` returns an HTML page (used in an iframe);
  we request `isHtml=false` to get structured data. **Open item:** confirm the JSON shape
  during implementation; if the endpoint only emits HTML, parse/normalize it.

## 4. Architecture

```
Claude Desktop ──stdio──▶ panorama-mcp (FastMCP)
                              │
                              ├─ server.py      tool definitions (thin wrappers, docstrings)
                              ├─ client.py      PanoramaClient: login + in-memory token + 401 retry + get()
                              ├─ config.py      env settings (base URL, email, password, timeout)
                              ├─ statistics.py  time-based password + isHtml handling
                              └─ formatting.py  trim/normalize helpers (dates, money, paging)
                              │
                              └──https──▶ Panorama API (/admin/api/v1, /api/v1)
```

Design principles:
- **One thin API client** owns auth + HTTP; **each tool** is a small, independently
  testable function that maps inputs → a `client.get(...)` call → a trimmed result.
- Tools return **compact JSON** (only useful fields; ISO datetimes normalized; money as
  numbers in UAH) to keep token cost and noise low. List tools return
  `{ "total_count": n, "page": p, "page_size": s, "items": [...] }`.
- Tools **never raise** out of the server: API/network errors are caught and returned as a
  clear, human-readable message.

## 5. Tool set

### 5.1 Core tools (priority — v1)

| Tool | Method + Endpoint | Inputs | Notes |
|---|---|---|---|
| `get_bookings` | `GET /admin/api/v1/booking` | `start_date?`, `end_date?`, `hall_id?`, `client_id?`, `page=1`, `page_size=50`, `order?`, `filtering?`, `include_deleted=false` | Flagship list/filter. "Today's bookings" → Claude passes today's date as start & end. Maps to `GetBookingsResponse`. `order`/`filtering` map to API `order`/`filtering` enums. `include_deleted` → `sendDeleted`. |
| `get_booking` | `GET /api/v1/booking/{bookingId}` | `booking_id` | Full detail: hall, equipment, client, payment. Maps to `GetBookingDetailsResponse`. |
| `search_clients` | `GET /admin/api/v1/booking/clients` | `query` (min 3 chars), `page=1`, `page_size=20` | Quick search by name/phone (`quickSearch`). Returns id/name/phone/email. |
| `get_clients` | `GET /admin/api/v1/clients` | `search?`, `in_blacklist?`, `sort_by?`, `sort_direction?`, `page=1`, `page_size=20` | Client directory w/ stats (balance, totals, blacklist, discount). Maps to `GetClientsInformationResponse`. Params: `Search`, `IsInBlackList`, `SortBy`, `SortDirection`, `PageNumber`, `PageSize`. |
| `get_client` | `GET /admin/api/v1/booking/client/{id}` | `client_id` | Single client detail. |
| `get_statistics` | `GET /api/v1/booking/statistics` | `date` (`yyyy-MM-dd`) | Booking stats for a date. Auto-computes `password = current_minute × 3`; requests `isHtml=false`. |

### 5.2 Also recommended for v1

| Tool | Method + Endpoint | Inputs |
|---|---|---|
| `get_halls` | `GET /api/v1/halls` | — |
| `get_available_slots` | `GET /api/v1/halls/{hallId}/slots` | `hall_id`, `date` |
| `get_available_dates` | `GET /api/v1/halls/{hallId}/dates` | `hall_id` |
| `get_equipment` | `GET /api/v1/booking/equipment/available` | `start_date`, `end_date`, `booking_id?` |
| `get_booking_comments` | `GET /admin/api/v1/booking/comments` | `date` |

### 5.3 Optional / easy to add later

`get_price_history` (`GET /admin/api/v1/booking/{bookingId}/price-history`),
`get_notifications` (`GET /admin/api/v1/booking/notifications?count=`),
`get_promotions` (`GET /admin/api/v1/promotions?page=&pageSize=`),
`get_bonus_statistics` (`GET /admin/api/v1/reports/statistics/bonuses?startDate=&endDate=`),
`list_staff` (`GET /admin/api/v1`),
`get_checked_in_staff` (`GET /admin/api/v1/checked-in`).

## 6. Authentication & API client

- **Settings** (env, via `pydantic-settings`): `PANORAMA_BASE_URL`
  (default `https://api.panorama-studio.com.ua`), `PANORAMA_EMAIL`, `PANORAMA_PASSWORD`,
  optional `PANORAMA_TIMEOUT` (default 30s).
- **`PanoramaClient`** (`httpx.AsyncClient`):
  - `_login()` → `POST /api/v1/user/login?email=&password=`, parse `jwtToken`, store in memory.
  - `get(path, params)` → ensure token (lazy login), add bearer header, send request.
    On `401` → re-login **once** → retry. On other non-2xx → raise `PanoramaApiError(status, body)`
    with a concise message.
  - `asyncio.Lock` around login to avoid concurrent duplicate logins.
  - Token kept **only in memory**; never persisted or logged. Credentials only from env.
- **Auth verification** for diagnostics: `GET /admin/api/v1/booking/is-alive`.

## 7. Error handling

- Tools catch `PanoramaApiError` / network errors and return a clear string, e.g.
  *"Could not fetch bookings: 401 — check PANORAMA_EMAIL / PANORAMA_PASSWORD."*
- Invalid/missing dates → helpful hint with the expected `yyyy-MM-dd` format.
- Empty results → explicit message, e.g. *"No bookings found for 2026-05-20."*
- HTTP timeout = `PANORAMA_TIMEOUT`; network failures → friendly message.

## 8. Output shaping

- Whitelist useful fields per tool; drop internal noise (e.g. image URLs) unless helpful.
- Normalize ISO 8601 datetimes; keep money as numeric UAH.
- List envelope: `{ total_count, page, page_size, items }`.
- Optionally include a one-line human summary alongside structured data.

## 9. Install & run (Claude Desktop)

Run via `uv`. Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "panorama": {
      "command": "uv",
      "args": ["--directory", "/Users/vki/Desktop/panorama_mcp", "run", "panorama-mcp"],
      "env": {
        "PANORAMA_EMAIL": "you@panorama-studio.com.ua",
        "PANORAMA_PASSWORD": "••••••"
      }
    }
  }
}
```

README documents: install `uv`, set env, add the snippet, restart Claude Desktop, verify
via the tools (hammer) icon and a test query ("show today's bookings"). Local testing
without Claude Desktop via the MCP Inspector: `uv run mcp dev src/panorama_mcp/server.py`.

## 10. Testing

- **Unit** (`pytest` + `respx` to mock `httpx`): auth + 401 re-login/retry; each tool's
  request construction & output shaping; statistics password computation + html/json path;
  error mapping.
- **Smoke**: one live, read-only integration check gated on real creds in `.env`.
- Built **test-first** (per superpowers TDD).

## 11. Project structure

```
panorama_mcp/
├── pyproject.toml            # mcp[cli], httpx, pydantic, pydantic-settings; py>=3.10; script: panorama-mcp
├── README.md                 # setup + Claude Desktop config snippet + Inspector usage
├── .env.example              # PANORAMA_BASE_URL, PANORAMA_EMAIL, PANORAMA_PASSWORD, PANORAMA_TIMEOUT
├── .gitignore                # .env, .venv, __pycache__
├── src/panorama_mcp/
│   ├── __init__.py
│   ├── __main__.py           # entry point: run stdio server
│   ├── server.py             # FastMCP() + @mcp.tool definitions (thin)
│   ├── client.py             # PanoramaClient: login, token cache, 401 retry, get()
│   ├── config.py             # Settings (pydantic-settings)
│   ├── statistics.py         # password computation + isHtml handling
│   └── formatting.py         # trim/normalize helpers
└── tests/
    ├── test_client.py
    ├── test_tools.py
    └── test_statistics.py
```

## 12. Security & privacy (honest caveats)

- Read-only is enforced by **only registering GET tools** — no write tools exist in the codebase.
- Returned data (client names, phones, emails, revenue) is **sensitive PII** and will be
  sent to Claude. Acceptable for a local, single-user, owner-operated setup; stated plainly.
- The admin credentials themselves grant full API access at the HTTP layer; we only *expose*
  reads through MCP.
- The statistics `password` is **not real security** (time-based); we merely replicate it.
- Secrets live in env only; `.env` is gitignored and never logged.

## 13. Out of scope (v1)

- Any write/mutation tools (create/update/cancel/pay/promocode/check-in/outcome).
- Remote hosting, OAuth, multi-user, or packaging as a one-click extension (.mcpb/DXT).
- Mobile-client (`/mobile/...`) and Monobank webhook endpoints.
- Binary finance-report download (`/admin/api/v1/reports/report/finance`).

## 14. Open items to confirm during implementation

1. JSON shape of `GET /api/v1/booking/statistics?isHtml=false` (vs HTML-only).
2. Exact enum values for `order` (`Order`) and `filtering` (`FilteringField`).
3. Whether `get_client` is best served by `/admin/api/v1/booking/client/{id}` or a
   per-id variant of `/admin/api/v1/clients`.
