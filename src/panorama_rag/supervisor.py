"""The LangGraph supervisor: one classification, then one specialist.

    question ─► route ─┬─► archive_agent   (Chroma: Telegram conversations)
                       ├─► bookings_agent  (Panorama API via MCP)
                       └─► out_of_scope    (no LLM, no tools)  ─► END

Routing out-of-scope questions here rather than inside a specialist is a real
saving: "what's the weather" costs one small classification call instead of a
full agent run that ends in a refusal.

Known limitation, accepted by design: a question spanning both domains ("the
client from the shoe-store chat — did they book a hall?") goes to exactly one
specialist and will come back partial. Adding a `both` destination that fans out
and merges is the upgrade path.
"""

import logging
from typing import Annotated, Any

from langchain.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict

from .agent import build_archive_agent, build_bookings_agent, build_model
from .config import Settings
from .rendering import render
from .schemas import NoInfo, Route

log = logging.getLogger("panorama_rag.supervisor")

ARCHIVE, BOOKINGS, OUT_OF_SCOPE = "archive", "bookings", "out_of_scope"


class SupervisorState(TypedDict):
    """Shared with both subagents: `create_agent` graphs read `messages` and
    write `structured_response`, so the parent must carry both under the same
    names and reducers."""

    messages: Annotated[list, add_messages]
    structured_response: Any
    route: str


ROUTER_PROMPT = """\
Classify the user's latest question by which source can answer it. Use the whole \
conversation for context: a short follow-up like "and tomorrow?" belongs to the \
same source as the question before it.

Do not answer the question. Only classify it."""


def build_supervisor(settings: Settings, store, chats, booking_tools,
                     *, checkpointer=None):
    """Wire the graph. `booking_tools` may be an empty list, in which case
    booking questions are answered with a clear NoInfo instead of crashing —
    the archive half stays usable when the API or MCP is down."""
    router = build_model(settings, settings.router_model).with_structured_output(Route)
    archive_agent = build_archive_agent(settings, store, chats)
    bookings_agent = build_bookings_agent(settings, booking_tools) if booking_tools else None

    async def route(state: SupervisorState) -> dict:
        messages = [{"role": "system", "content": ROUTER_PROMPT}, *state["messages"]]
        decision = await router.ainvoke(messages)
        log.info("route -> %s (%s)", decision.destination, decision.reason)
        return {"route": decision.destination}

    def choose(state: SupervisorState) -> str:
        destination = state["route"]
        if destination == BOOKINGS and bookings_agent is None:
            log.warning("booking tools unavailable; answering with NoInfo")
            return OUT_OF_SCOPE
        return destination

    def out_of_scope(state: SupervisorState) -> dict:
        """Refuse without spending a model call or a tool call."""
        unavailable = state["route"] == BOOKINGS
        response = NoInfo(
            reason="not_in_history" if unavailable else "out_of_scope",
            message=(
                "The Panorama Studio API is not reachable right now, so I can't answer "
                "booking questions."
                if unavailable else
                "I can only answer questions about your Telegram archive or Panorama "
                "Studio's bookings and clients."
            ),
        )
        return {"structured_response": response,
                "messages": [AIMessage(render(response))]}

    builder = StateGraph(SupervisorState)
    builder.add_node("route", route)
    builder.add_node(ARCHIVE, archive_agent)
    builder.add_node(OUT_OF_SCOPE, out_of_scope)
    if bookings_agent is not None:
        builder.add_node(BOOKINGS, bookings_agent)

    builder.add_edge(START, "route")
    builder.add_conditional_edges(
        "route", choose,
        {k: k for k in ([ARCHIVE, OUT_OF_SCOPE] + ([BOOKINGS] if bookings_agent else []))},
    )
    for node in [ARCHIVE, OUT_OF_SCOPE] + ([BOOKINGS] if bookings_agent else []):
        builder.add_edge(node, END)

    return builder.compile(checkpointer=checkpointer)
