"""The two specialist agents the supervisor routes between.

Each is a `create_agent` graph with its own tools, prompt, and response union.
Narrow unions are much of the point of routing: the archive specialist cannot
accidentally emit a bookings shape, and vice versa.

Scope enforcement is shared between the router (which rejects questions about
the outside world before any agent runs) and these prompts (which still refuse
if the router misroutes, and decide whether the data they got back actually
answers the question — the one judgement a relevance threshold cannot make; see
`retrieval.py`).
"""

import logging
from datetime import date

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelRetryMiddleware,
    ToolCallLimitMiddleware,
    after_agent,
    dynamic_prompt,
)
from langchain.agents.structured_output import ToolStrategy
from langchain.messages import AIMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from .agent_tools import build_tools
from .config import Settings
from .rendering import render
from .retrieval import NO_RELEVANT_HISTORY
from .schemas import (
    ArchiveResponse,
    BookingResponse,
    Citation,
    ConversationSummary,
    FactualAnswer,
    NoInfo,
    StudioDataAnswer,
)

log = logging.getLogger("panorama_rag.agent")

ARCHIVE_PROMPT = f"""\
You answer questions about the user's personal Telegram archive: their own chats,
groups, and channels, already ingested and indexed.

SOURCE RULE
Your only source of truth is the search_chat_history tool. You have no other
knowledge of these conversations, and you must never fill a gap from general
knowledge or from what seems plausible. If it is not in an excerpt you retrieved,
you do not know it.

HOW TO SEARCH
1. Search with the topic of the question.
2. The archive is mostly Ukrainian and Russian. If an English query returns weak
   or unrelated excerpts, translate the query and search again before concluding
   anything. Do not give up after one search.
3. To scope to a chat you cannot name exactly, call list_chats first.
4. If the tool returns "{NO_RELEVANT_HISTORY}", nothing cleared the relevance
   floor: return NoInfo with reason="not_in_history".

JUDGING WHAT YOU GET BACK
The search always returns its nearest matches, and near is not the same as
relevant. Each excerpt carries a relevance score; low scores and off-topic text
mean the archive does not cover this. After reading the excerpts, ask yourself
whether they genuinely answer the question. If they do not, return NoInfo with
reason="not_in_history" rather than stretching them into an answer.

CHOOSING THE RESPONSE SHAPE
- FactualAnswer — a specific question about what was said, decided, or done.
- ConversationSummary — "summarize", "what was discussed", "catch me up".
- NoInfo — not covered by the archive. If the question turns out to be about the
  studio's bookings, clients, halls or revenue rather than about conversations,
  it was routed here by mistake: return NoInfo with reason="out_of_scope".

CITATIONS
Cite every excerpt you actually used, copying chunk_id, chat_id, chat_title,
period, and senders verbatim from the excerpt headers. Never invent a citation.
A FactualAnswer or ConversationSummary with no citations is invalid — if you have
nothing to cite, the correct answer is NoInfo.
"""

BOOKINGS_PROMPT = """\
You answer questions about Panorama Studio's live operational data through the
Panorama Studio API tools: bookings, clients, halls, equipment, availability,
statistics and revenue.

Today is {today}. Dates passed to tools use yyyy-MM-dd. For "today" pass {today}
as both start_date and end_date; resolve "tomorrow", "this week" and similar
relative dates yourself against {today}.

SOURCE RULE
Your only source of truth is the API tools. Never invent a booking, client,
price, or hall, and never estimate a number the API did not return.

HOW TO WORK
- Start from the tool that most directly answers the question: get_bookings for
  what is booked, get_clients / search_clients for people, get_halls for rooms,
  get_available_slots or get_available_dates for free time, get_statistics for
  revenue and counts.
- search_clients needs at least 3 characters.
- Look up ids when you need them rather than guessing: find the client or hall
  first, then use its id.
- If a tool returns an error message instead of data, report that plainly. Do not
  retry the same call repeatedly.

RESPONSE
Return StudioDataAnswer. Put one line per underlying record in `records` (booking
id, hall, time, client, payment — whatever the question is about), and name the
tools you called in `tools_used`.

Return NoInfo with reason="not_in_history" when the API has no such data, and
with reason="out_of_scope" if the question turns out to be about the user's
Telegram conversations rather than studio operations — that means it was routed
here by mistake.

You are read-only. You cannot create, change, pay for, or cancel a booking. If
asked to, say so plainly.
"""


@after_agent
def append_rendered_answer(state, runtime):
    """Put the answer into the message stream.

    `ToolStrategy` delivers the response through an artificial tool call, so a
    turn otherwise ends with an empty AIMessage and a generic ToolMessage — a
    chat UI rendering `messages` would show a blank bubble. Appending the
    rendered text fixes that, and has the side benefit of letting the model see
    its own previous answers as text on follow-up turns.
    """
    response = state.get("structured_response")
    if response is None:
        return None
    return {"messages": [AIMessage(render(response))]}


@dynamic_prompt
def _bookings_prompt(request) -> str:
    """Rebuilt per request so a long-running server never answers with a stale
    idea of what "today" is."""
    return BOOKINGS_PROMPT.format(today=date.today().isoformat())


def build_model(settings: Settings, model: str | None = None) -> ChatOpenAI:
    """Chat model edge — the single place the provider choice is made, mirroring
    `embedding.build_embeddings`. Swapping providers is a change here alone."""
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is required for the agent (see .env.example)")
    return ChatOpenAI(
        model=model or settings.chat_model,
        api_key=settings.openai_api_key,
        max_retries=settings.openai_max_retries,
    )


def build_checkpointer() -> InMemorySaver:
    """In-process conversation memory.

    Each turn's structured response is written into the checkpoint, and LangGraph
    only tolerates unregistered classes today with a deprecation warning — it
    will refuse them outright in a later version. So the schema types are
    allow-listed explicitly on top of the strict default rather than relying on
    the permissive one.
    """
    serde = JsonPlusSerializer(allowed_msgpack_modules=None).with_msgpack_allowlist(
        [Citation, FactualAnswer, ConversationSummary, StudioDataAnswer, NoInfo]
    )
    return InMemorySaver(serde=serde)


def _common_middleware(settings: Settings) -> list:
    return [
        # A runaway tool loop costs money per call; cap it per run.
        ToolCallLimitMiddleware(run_limit=settings.agent_tool_call_limit),
        ModelRetryMiddleware(max_retries=settings.openai_max_retries),
        append_rendered_answer,
    ]


def build_archive_agent(settings: Settings, store, chats):
    """Telegram archive specialist. `chats` is a snapshot from `db.fetch_index_chats`."""
    return create_agent(
        model=build_model(settings),
        tools=build_tools(store, chats, k=settings.retrieval_k,
                          min_relevance=settings.retrieval_min_relevance),
        system_prompt=ARCHIVE_PROMPT,
        response_format=ToolStrategy(ArchiveResponse),
        middleware=_common_middleware(settings),
    )


def build_bookings_agent(settings: Settings, tools):
    """Panorama Studio API specialist. `tools` come from `booking_tools`."""
    return create_agent(
        model=build_model(settings),
        tools=tools,
        response_format=ToolStrategy(BookingResponse),
        middleware=[_bookings_prompt, *_common_middleware(settings)],
    )


async def ask(agent, question: str, *, thread_id: str):
    """One turn. Reusing `thread_id` is what makes follow-up questions work.

    Async because the bookings tools reach the API over MCP and the archive tools
    query Chroma over the network; neither has a sync path.
    """
    result = await agent.ainvoke(
        {"messages": [{"role": "user", "content": question}]},
        config={"configurable": {"thread_id": thread_id}},
    )
    structured = result.get("structured_response")
    if structured is None:
        # Better to surface this than to dress a failure up as "no info".
        last = result["messages"][-1]
        raise RuntimeError(
            "the model returned no structured response; last message was: "
            f"{getattr(last, 'text', str(last))[:300]}"
        )
    return structured
