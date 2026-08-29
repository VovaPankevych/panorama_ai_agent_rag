# Panorama Studio MCP Server

Read-only [MCP](https://modelcontextprotocol.io) server exposing the Panorama Studio
admin API to Claude Desktop: bookings, clients, statistics, halls, equipment.

## Setup

1. Install [uv](https://docs.astral.sh/uv/): `curl -LsSf https://astral.sh/uv/install.sh | sh`
2. `uv sync`
3. `cp .env.example .env` and fill in `PANORAMA_EMAIL` / `PANORAMA_PASSWORD`.

## Test it locally (MCP Inspector)

```bash
uv run mcp dev src/panorama_mcp/server.py
```
Open the printed URL; you should see 11 tools. Try `get_bookings` with today's date.

## Add to Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "panorama": {
      "command": "uv",
      "args": ["--directory", "/Users/vki/Desktop/panorama_mcp", "run", "panorama-mcp"],
      "env": {
        "PANORAMA_EMAIL": "you@panorama-studio.com.ua",
        "PANORAMA_PASSWORD": "your-password"
      }
    }
  }
}
```
Restart Claude Desktop, open the tools (hammer) icon, and ask: *"Show today's bookings."*

## Tools

`get_bookings`, `get_booking`, `search_clients`, `get_clients`, `get_client`,
`get_statistics`, `get_halls`, `get_available_slots`, `get_available_dates`,
`get_equipment`, `get_booking_comments`.

## Development

```bash
uv run pytest -q
```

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
