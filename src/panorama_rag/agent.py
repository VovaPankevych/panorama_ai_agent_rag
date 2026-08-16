"""The RAG agent: model + tools + memory + a response schema it must fill.

Scope enforcement lives mostly in SYSTEM_PROMPT, and that is a measured choice,
not laziness. The retrieval floor cannot separate in-scope from out-of-scope
questions on this corpus — see the note in `retrieval.py` — so the model is asked
to do the one thing a threshold cannot: read the excerpts and decide whether they
actually answer the question. `NoInfo` is a member of the response union, so that
decision comes back as data rather than prose.
"""

import logging

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelRetryMiddleware,
    ToolCallLimitMiddleware,
    after_agent,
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
    AgentResponse,
    Citation,
    ConversationSummary,
    FactualAnswer,
    NoInfo,
)

log = logging.getLogger("panorama_rag.agent")

# Distinguishes "caller said nothing" from "caller explicitly wants no
# checkpointer" — the Agent Server provides its own persistence and the docs say
# not to pass one, while the CLI needs an in-process saver.
_DEFAULT_CHECKPOINTER = object()

SYSTEM_PROMPT = f"""\
You answer questions about the user's personal Telegram archive: their own chats,
groups, and channels, already ingested and indexed.

SOURCE RULE
Your only source of truth is the search_chat_history tool. You have no other
knowledge of these conversations, and you must never fill a gap from general
knowledge or from what seems plausible. If it is not in an excerpt you retrieved,
you do not know it.

SCOPE
Answer only questions about the chat archive. A question about the outside world
— weather, news, sport, public figures, general trivia, arithmetic, coding help —
is out of scope even if the archive happens to mention that topic. Return NoInfo
with reason="out_of_scope" immediately, without searching.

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
- NoInfo — out of scope, or not covered by the archive.

CITATIONS
Cite every excerpt you actually used, copying chunk_id, chat_id, chat_title,
period, and senders verbatim from the excerpt headers. Never invent a citation.
A FactualAnswer or ConversationSummary with no citations is invalid — if you have
nothing to cite, the correct answer is NoInfo.
"""


def build_model(settings: Settings) -> ChatOpenAI:
    """Chat model edge — the single place the provider choice is made, mirroring
    `embedding.build_embeddings`. Swapping providers is a change here alone."""
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is required for the agent (see .env.example)")
    return ChatOpenAI(
        model=settings.chat_model,
        api_key=settings.openai_api_key,
        max_retries=settings.openai_max_retries,
    )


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


def build_checkpointer() -> InMemorySaver:
    """In-process conversation memory.

    Each turn's structured response is written into the checkpoint, and LangGraph
    only tolerates unregistered classes today with a deprecation warning — it
    will refuse them outright in a later version. So the schema types are
    allow-listed explicitly on top of the strict default rather than relying on
    the permissive one.
    """
    serde = JsonPlusSerializer(allowed_msgpack_modules=None).with_msgpack_allowlist(
        [Citation, FactualAnswer, ConversationSummary, NoInfo]
    )
    return InMemorySaver(serde=serde)


def build_agent(settings: Settings, store, chats, *, checkpointer=_DEFAULT_CHECKPOINTER):
    """Assemble the agent. `chats` is a snapshot from `db.fetch_index_chats`.

    Omit `checkpointer` for an in-process saver (the CLI). Pass `None` to run
    without one, which is what the Agent Server needs — it manages persistence
    itself.
    """
    tools = build_tools(store, chats, k=settings.retrieval_k,
                        min_relevance=settings.retrieval_min_relevance)
    if checkpointer is _DEFAULT_CHECKPOINTER:
        checkpointer = build_checkpointer()
    return create_agent(
        model=build_model(settings),
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        response_format=ToolStrategy(AgentResponse),
        checkpointer=checkpointer,
        middleware=[
            # A runaway search loop costs money per call; cap it per run.
            ToolCallLimitMiddleware(run_limit=settings.agent_tool_call_limit),
            ModelRetryMiddleware(max_retries=settings.openai_max_retries),
            append_rendered_answer,
        ],
    )


def ask(agent, question: str, *, thread_id: str):
    """One turn. Reusing `thread_id` is what makes follow-up questions work."""
    result = agent.invoke(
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
