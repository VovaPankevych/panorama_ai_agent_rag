"""Entry point for the Agent Server (`langgraph dev`), named in langgraph.json.

Separate from `cli.py` because the server owns the lifecycle here: it calls this
factory once at startup, and it supplies persistence itself — hence
`checkpointer=None`, which the supervisor passes straight to `compile()`.
"""

import logging

from .booking_tools import load_booking_tools
from .cli import load_chats
from .config import get_settings
from .supervisor import build_supervisor
from .vectorstore import build_store_async

log = logging.getLogger("panorama_rag.graph")


async def make_graph(config=None):
    """Build the supervisor for the server. Async because the chat snapshot is a
    DB read and the booking tools come from an MCP session."""
    settings = get_settings()
    chats = await load_chats(settings)
    store = await build_store_async(settings)
    try:
        booking_tools = await load_booking_tools(settings)
    except Exception as err:
        # The archive half must still serve if the studio API or MCP is down.
        log.warning("booking tools unavailable (%s); archive questions still work", err)
        booking_tools = []
    log.info("supervisor ready: %s chats, %s booking tools",
             len(chats), len(booking_tools))
    return build_supervisor(settings, store, chats, booking_tools, checkpointer=None)
