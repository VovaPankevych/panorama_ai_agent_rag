"""Bookings tools, loaded from the panorama_mcp server over stdio.

**Session lifetime — the hard-won bit.** An earlier version held one MCP session
open for the process lifetime, to keep a single subprocess and a single Panorama
login. That is invalid here: `client.session()` is an anyio task group, and
entering it in the graph factory's task while the server exits it from a
different task raises

    RuntimeError: Attempted to exit a cancel scope that isn't the current
    task's current cancel scope

which tears the stream down and leaves every later tool call failing with
`anyio.ClosedResourceError`. It survives a plain script (nothing tears the scope
down) and dies under the ASGI server, which is the worst kind of bug.

So tools are loaded through `MultiServerMCPClient.get_tools()`, whose contract is
one short-lived session per call, opened and closed inside the calling task. The
cost is a subprocess spawn and a fresh Panorama login per tool call. The upside
of that cost: a token can never go stale, so 401-on-expiry cannot happen at all —
and the MCP client's own 401 retry still covers a token revoked mid-call.

To get one long-lived login back, run panorama_mcp as an HTTP server and switch
`transport` to `"http"`: sessions stay per-call and cheap, while the server
process keeps one token. That needs a third process, so it is not the default.
"""

import logging
import sys
from pathlib import Path

from langchain_mcp_adapters.client import MultiServerMCPClient

from .config import Settings

log = logging.getLogger("panorama_rag.booking_tools")

_tools: list | None = None


def server_config(settings: Settings) -> dict:
    """stdio launch config for the panorama_mcp server.

    Launched as `python -m panorama_mcp` using *this* interpreter: since
    panorama_mcp is a workspace member it lives in the same venv, so there is no
    second environment to resolve.

    `cwd` matters. panorama_mcp's Settings read `.env` relative to the working
    directory, so the process is started inside its own directory — that is what
    keeps the "leave the credentials in panorama_mcp/.env" path working.

    Anything set here is forwarded and wins over `panorama_mcp/.env`; anything
    left unset falls through to that file. The MCP SDK merges what we pass over
    its safe default environment (`{**get_default_environment(), **env}`), so
    forwarding a partial set does not strip PATH and friends.
    """
    path = Path(settings.panorama_mcp_path)
    if not path.is_absolute():
        # Relative to the repo root (this file is src/panorama_rag/booking_tools.py).
        path = (Path(__file__).resolve().parents[2] / path).resolve()
    if not path.exists():
        raise RuntimeError(
            f"panorama_mcp not found at {path} — set PANORAMA_MCP_PATH in .env"
        )

    config = {
        "transport": "stdio",
        "command": sys.executable,
        "args": ["-m", "panorama_mcp"],
        "cwd": str(path),
    }
    env = {
        name: str(value)
        for name, value in (
            ("PANORAMA_EMAIL", settings.panorama_email),
            ("PANORAMA_PASSWORD", settings.panorama_password),
            ("PANORAMA_BASE_URL", settings.panorama_base_url),
            ("PANORAMA_TIMEOUT", settings.panorama_timeout),
        )
        if value is not None and str(value) != ""
    }
    if env:
        config["env"] = env
    return config


async def load_booking_tools(settings: Settings) -> list:
    """The MCP tool list.

    Cached because *listing* the tools costs a subprocess; the tools themselves
    are stateless wrappers that open their own session per invocation, so they
    stay valid across tasks and requests.
    """
    global _tools
    if _tools is None:
        client = MultiServerMCPClient({"panorama": server_config(settings)})
        _tools = await client.get_tools()
        log.info("loaded %s booking tools from panorama_mcp: %s",
                 len(_tools), ", ".join(t.name for t in _tools))
    return _tools


def reset() -> None:
    """Drop the cached tool list so the next call re-lists them."""
    global _tools
    _tools = None
