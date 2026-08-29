# Panorama Studio MCP Server — Public Remote (Multi-Tenant) Design Spec

- **Date:** 2026-06-01
- **Status:** Approved (design); pending implementation plan
- **Author:** vki + Claude
- **Builds on:** the local read-only server — [2026-06-01-panorama-mcp-server-design.md](2026-06-01-panorama-mcp-server-design.md)

## 1. Purpose

Make the existing local read-only MCP server **publicly installable** so the owner's
friends — who are **other Panorama Studio owners** with their own accounts on the same
`panorama-studio.com.ua` backend — can add it as a **custom connector** in Claude
**browser, mobile, and desktop**.

Each friend logs in with **their own** panorama credentials and sees **only their own**
studio's data (multi-tenant). The server stores **no passwords and no server-side state**:
the friend's panorama JWT is encrypted and sealed inside the OAuth token that Claude holds.

The 11 tools and the **read-only** guarantee are unchanged. What changes is the
**transport** (local stdio → remote streamable HTTP) and **auth** (single hardcoded admin
login → per-friend OAuth 2.1 brokering the panorama login).

## 2. Confirmed decisions

| Decision | Choice |
|---|---|
| Clients to support | Claude **browser + mobile + desktop** (all via remote connector) |
| Identity model | **Multi-tenant** — each friend authenticates with their OWN panorama account; sees only their own studio |
| Credential handling | **No stored passwords.** Validate live; seal the resulting panorama JWT into the OAuth token. Re-login when it expires |
| OAuth authorization server | **We own it** (no managed provider, no subscription, no DB) |
| State | **Fully stateless** — everything needed is sealed inside the token Claude holds |
| Hosting | **Vercel** (Python serverless / Fluid compute + `mcp-handler`) |
| Client registration | **Manual OAuth client** (we issue a client_id) is the documented happy path; **DCR (RFC 7591)** supported as automatic fallback |
| Read-only | **Preserved** — only GET tools + the single login POST |

## 3. Verified facts (checked live / from docs, 2026-06-01)

- **Claude connectors require OAuth 2.1** (auth-code + PKCE/S256 + consent). Pasted bearer
  tokens, tokens-in-URL, and pure client-credentials are **not** supported.
  ([Claude connector auth docs](https://claude.com/docs/connectors/building/authentication))
- **DCR is not strictly required.** Claude supports three client-registration paths: DCR,
  CIMD, and **Anthropic-held credentials** (user pastes a client_id/secret we issue in
  *Advanced settings*). We use the manual path as the happy path; DCR as fallback.
- **Server must expose** `/.well-known/oauth-protected-resource` (RFC 9728) and, as the
  authorization server, RFC 8414 metadata at `/.well-known/oauth-authorization-server`;
  return `401` with `WWW-Authenticate: Bearer resource_metadata=…` on missing/invalid
  token; PKCE S256; `application/x-www-form-urlencoded` on `/token`.
- **Panorama JWT lifetime ≈ 75 hours** (verified by decoding `exp`−`now`); claims include
  email + role; **no refresh token exists**. So a sealed token's TTL = the JWT's remaining
  life, and renewal = re-login. This is why "no stored passwords" implies periodic re-auth.
- **Panorama login** = `POST /api/v1/user/login?email=&password=` (query params) → `jwtToken`.
  Credentials must never be logged (httpx request-logging already silenced in the local
  server; carries over and is mandatory here).
- **Vercel is serverless/stateless** → an in-memory JWT cache would not survive; the sealed
  token design makes the server stateless, which is exactly the right fit.

## 4. Architecture

```
Claude (browser / mobile / desktop)
        │  1. OAuth 2.1 + PKCE  (discovery → /authorize → /token)
        ▼
┌─────────────────────────────────────────────────────────┐
│  panorama-mcp  (Vercel, Python, fully stateless)          │
│                                                           │
│  OAuth authorization server (we own it):                  │
│   • GET  /.well-known/oauth-protected-resource            │
│   • GET  /.well-known/oauth-authorization-server          │
│   • GET  /authorize  → renders panorama LOGIN page        │
│   • POST /authorize  → validates creds live @ panorama,   │
│                        mints PKCE-bound auth code          │
│   • POST /token      → PKCE verify → issues SEALED token   │
│   • POST /register   → DCR (optional; manual client also) │
│                                                           │
│  MCP endpoint  /mcp  (streamable HTTP):                   │
│   • verify sealed token → unseal panorama JWT             │
│   • run the 11 read-only tools AS THAT FRIEND             │
└─────────────────────────────────────────────────────────┘
        │  Authorization: Bearer <friend's panorama JWT>
        ▼
   Panorama API  (api.panorama-studio.com.ua)
```

**Sealed-token mechanism (the core trick):** on successful login we take the friend's
~75h panorama JWT, encrypt it with AEAD using a server secret (`SEALING_KEY`), and embed
that ciphertext (plus expiry) in the OAuth access token returned to Claude. Each `/mcp`
call returns the token; we decrypt → recover the panorama JWT → call panorama as the
friend. The server keeps **zero** state. When the JWT expires (~75h), the token is
rejected with a `401` and Claude transparently restarts the OAuth flow (friend re-logs in).

## 5. Components

| Unit | New/Changed | Responsibility |
|---|---|---|
| `client.py` | reuse + 1 method | Existing `PanoramaClient` (login→JWT, 401 retry, 11 GETs). Add `login_and_return_jwt(email, password) -> str` for the auth layer to validate creds and obtain a JWT without the module singleton. |
| `sealing.py` | **new** | `seal(jwt: str, expires_at: int) -> str` / `unseal(token: str) -> SealedPayload`. AEAD (e.g. `cryptography` Fernet or libsodium secretbox) with `SEALING_KEY`. Pure & unit-testable. Tamper → reject; expiry carried & enforced. |
| `oauth.py` | **new** | OAuth 2.1 authorization server: discovery metadata builders; `GET/POST /authorize`; `POST /token` (PKCE S256 verify, short-lived ~60s codes); `POST /register` (DCR + manual client). |
| `login_page.py` | **new** | Mobile-responsive HTML login form (see §6). The only UI. |
| `app.py` | **new** | Starlette/ASGI app: OAuth routes + `/mcp` streamable-HTTP via `mcp-handler`, with a token verifier that unseals the panorama JWT and makes it available per-request. Vercel entrypoint target. |
| `server.py` | reuse + refactor | Same 11 `@mcp.tool()` functions, but each reads the **per-request** panorama JWT (from the unsealed token) instead of the module-level singleton, so calls act as the right friend. |
| `config.py` | reuse + fields | Add `SEALING_KEY`, `PUBLIC_BASE_URL`. Make `PANORAMA_EMAIL`/`PANORAMA_PASSWORD` optional (no longer the identity); keep `PANORAMA_BASE_URL`, `PANORAMA_TIMEOUT`. |
| `__main__.py` | reuse | Keep local stdio entry for the owner's own use. |

**Per-request identity:** `app.py`'s token verifier unseals → yields the panorama JWT into
the request context; `server.py` tools construct/charge a `PanoramaClient` (or pass the JWT
to `client.get`) for that request only. No shared client; no cross-tenant state.

## 6. Login page (`login_page.py`) — mobile-responsive (hard requirement)

The Claude **mobile** OAuth flow opens `/authorize` in a phone-sized webview, so the page
MUST be mobile-first:

- `<meta name="viewport" content="width=device-width, initial-scale=1">`; fluid
  single-column, centered `max-width` card; **no horizontal scroll**.
- Touch targets ≥ 44px; base font ≥ 16px (prevents iOS focus auto-zoom).
- `type="email"` + `inputmode="email"` + `autocomplete="username"`; `type="password"` +
  `autocomplete="current-password"` (phone keyboards + password managers).
- **Self-contained:** inline `<style>`, no external CSS/JS/CDN (renders in a restricted
  webview with no network dependency).
- System font stack; `prefers-color-scheme` dark-mode friendly.
- Shows a friendly inline error on bad credentials (re-prompt, not a 500).
- Verified manually at a 375px-wide viewport.

## 7. OAuth flow (friend experience, end to end)

1. Friend adds the connector URL in Claude → Claude reads discovery metadata → starts
   OAuth with PKCE (manual client_id we issued, or DCR).
2. Claude opens **`GET /authorize`** → friend sees the mobile-responsive login page → enters
   **their** panorama email/password.
3. **`POST /authorize`** validates live via `login_and_return_jwt`. Wrong creds → friendly
   re-prompt. Right → mint a short-lived auth code (≤60s) bound to the PKCE challenge,
   carrying the sealed JWT.
4. Claude calls **`POST /token`** with code + PKCE verifier → return the **sealed access
   token**; `expires_in` = panorama JWT's remaining ~75h.
5. Each tool call hits **`/mcp`** with the token → unseal → call panorama as the friend →
   trimmed read-only data.
6. On expiry → `401` + `WWW-Authenticate` → Claude restarts the flow → friend re-logs in.
   No refresh token, no stored secret.

**Invariant:** the panorama JWT exists only (a) in transit to/from panorama and
(b) encrypted inside Claude's token. Never on disk, in logs, or any store. Password is used
once in-memory then discarded.

## 8. Security

- **TLS only** — Vercel provides HTTPS; refuse to mint tokens unless `PUBLIC_BASE_URL` is https.
- **Passwords** — used once in-memory to call panorama, then discarded; never logged/stored.
  `_silence_credential_logging()` (httpx/httpcore → WARNING) carries over and is mandatory.
- **Sealed token** — AEAD authenticated encryption: tampering fails decryption; expiry bound
  to prevent replay of an expired JWT. `SEALING_KEY` only in Vercel env vars; rotation documented.
- **OAuth hardening** — PKCE **S256 required**; `state` validated; auth codes short-lived (≤60s; replayable within that window since the server is stateless — PKCE+redirect+client binding still gate redemption),
  short-lived (~60s); spec-compliant error responses.
- **Tenant isolation** — every request acts solely on its own unsealed JWT; no shared client.
- **Read-only preserved** — only GET tools + the single login POST exist in the codebase.
- **Documented residual risks:** (a) we are an identity broker — a `SEALING_KEY` compromise
  would expose in-flight JWTs → key rotation documented; (b) Anthropic holds the sealed token
  (same trust as any connector); (c) no built-in rate limiting on `/authorize` → a simple
  per-IP throttle is recommended as a follow-up.

## 9. Error handling

| Situation | Behavior |
|---|---|
| Wrong panorama creds | Friendly inline re-prompt on the login page (not a 500). |
| Expired/invalid sealed token | `401` + `WWW-Authenticate: Bearer resource_metadata=…` → Claude auto-restarts OAuth (seamless re-login). |
| Panorama API down / timeout | Existing `_guarded` readable messages surfaced via tools. |
| Malformed OAuth request | Spec-compliant OAuth error codes. |

## 10. Testing

- **Unit (mocked; no network, no real creds):** `sealing` round-trip + tamper/expiry
  rejection; `oauth` `/authorize` + `/token` happy & failure paths (bad creds, bad PKCE,
  reused code) with panorama mocked; token-verifier unseal→JWT injection; tools act
  per-request on the supplied JWT.
- **Integration (local):** full PKCE flow against mocked panorama → asserts a sealed token
  is issued and `/mcp` `tools/list` + a tool call succeed with it.
- **Manual (owner, real creds):** deploy a Vercel preview → add as a custom connector in
  Claude **browser + mobile + desktop** → log in → run "today's bookings"; verify the login
  page at 375px; confirm re-login works after token expiry.
- The existing **36 mocked tests stay green**.

## 11. Deployment (Vercel) & project layout

- Python serverless via **Fluid compute** + **`mcp-handler`** adapter mounting the ASGI app;
  `api/index.py` is the Vercel entrypoint importing `app`.
- **`vercel.json`** routes all paths to the Python function (our Starlette app dispatches
  `/.well-known/*`, `/authorize`, `/token`, `/register`, `/mcp`).
- **Stateless** → cold starts are harmless (sealed token carries all needed data).
- **Env vars (secrets, Vercel dashboard):** `SEALING_KEY` (32-byte generated key),
  `PUBLIC_BASE_URL` (deployed https URL). `PANORAMA_BASE_URL` defaults as before. **No**
  `PANORAMA_EMAIL`/`PANORAMA_PASSWORD` required.
- **Connector URL:** the `*.vercel.app` URL works; custom domain optional.

```
panorama_mcp/
├── api/
│   └── index.py            # Vercel entrypoint → imports app
├── vercel.json             # route everything to the Python function
├── requirements.txt        # mcp, httpx, pydantic, cryptography, starlette, mcp-handler
├── src/panorama_mcp/
│   ├── app.py              # NEW: ASGI app — OAuth routes + /mcp (token verifier)
│   ├── oauth.py            # NEW: authorization server
│   ├── sealing.py          # NEW: seal()/unseal() AEAD
│   ├── login_page.py       # NEW: mobile-responsive login HTML
│   ├── client.py           # + login_and_return_jwt()
│   ├── server.py           # tools read per-request JWT (not the singleton)
│   ├── config.py           # + SEALING_KEY, PUBLIC_BASE_URL; PANORAMA_* creds optional
│   ├── statistics.py       # unchanged
│   ├── formatting.py       # unchanged
│   └── __main__.py         # keep: local stdio still works for the owner
└── tests/                  # + test_sealing, test_oauth, test_app; existing 36 stay green
```

**Distribution to friends:** short README section — the connector URL + "add a custom
connector in Claude → log in with your panorama email/password." The same remote URL serves
desktop too (no per-friend local install). Manual OAuth-client path (paste a client_id we
issue) documented as the happy path; DCR automatic fallback.

## 12. Out of scope (v1)

- Stored passwords / credential vault / refresh tokens (explicitly avoided).
- Managed OAuth provider, database, or any server-side persistence.
- Admin dashboard, usage analytics, rate limiting beyond the documented recommendation.
- Write/mutation tools (read-only preserved).
- Required custom domain.
- Removing the local stdio path (kept for the owner's own use).

## 13. Open items to confirm during implementation

1. Exact `mcp-handler` (renamed `@vercel/mcp-adapter`) API for mounting a Python ASGI MCP
   app on Vercel, and how it surfaces the per-request token to the MCP layer.
2. Whether the MCP Python SDK's built-in OAuth provider interface
   (`OAuthAuthorizationServerProvider` / token-verifier) is ergonomic enough to use directly,
   or whether to implement the OAuth endpoints in plain Starlette routes alongside it.
3. AEAD primitive choice (`cryptography` Fernet vs libsodium secretbox) and `SEALING_KEY`
   format/generation, documented in the README.
4. Final discovery-metadata field values Claude expects for the manual-client path vs DCR.
