"""Entry point for the Agent Server (`langgraph dev`), named in langgraph.json.

Separate from `cli.py` because the server owns the lifecycle here: it calls this
factory once at startup, and it supplies persistence itself — hence
`checkpointer=None`, which `build_agent` reads as "do not attach one".
"""

import logging

from .agent import build_agent
from .cli import load_chats
from .config import get_settings
from .embedding import build_embeddings
from .vectorstore import build_store, verify_collection

log = logging.getLogger("panorama_rag.graph")


async def make_graph(config=None):
    """Build the agent for the server. Async because the chat snapshot is a DB read."""
    settings = get_settings()
    chats = await load_chats(settings)
    store = build_store(settings, build_embeddings(settings))
    verify_collection(store, settings)
    log.info("agent graph ready over %s chats", len(chats))
    return build_agent(settings, store, chats, checkpointer=None)
