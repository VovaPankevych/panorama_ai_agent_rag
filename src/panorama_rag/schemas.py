"""Structured response shapes the agent chooses between.

The agent is given this union as its `response_format`, so the *shape* of the
answer is itself a decision the model makes from the question. Field
descriptions are not documentation — they are the routing signal the model reads
when picking a schema, so keep them concrete.

`NoInfo` being a member of the union is what makes "I don't know" a
machine-readable outcome rather than prose that merely sounds like one.
"""

from typing import Literal, Union

from pydantic import BaseModel, Field


class Citation(BaseModel):
    """Where an answer came from. One per chunk actually used."""

    chat_title: str = Field(description="Title of the chat the excerpt came from")
    chat_id: int = Field(description="Telegram chat id of that chat")
    period: str = Field(
        description="When the cited conversation happened, e.g. '2026-08-14 18:00 to 18:24'"
    )
    senders: str = Field(description="Comma-separated names of who spoke in the excerpt")
    chunk_id: str = Field(description="Id of the source chunk, e.g. '-100:1:25'")


class FactualAnswer(BaseModel):
    """A direct answer to a specific question about what was said, decided, or
    done in the chat history. Use for who/what/when/whether questions."""

    answer: str = Field(description="The answer, stated directly, grounded only in the excerpts")
    citations: list[Citation] = Field(
        description="Every excerpt the answer relies on. Never empty for a real answer."
    )
    confidence: Literal["high", "medium", "low"] = Field(
        description="high: excerpts state it outright. medium: it is a fair inference. "
        "low: the excerpts only hint at it."
    )


class ConversationSummary(BaseModel):
    """An overview of a discussion, chat, or period rather than one fact. Use for
    'summarize', 'what was discussed', 'catch me up', 'what happened in X'."""

    summary: str = Field(description="Prose overview of what was discussed")
    key_points: list[str] = Field(description="The distinct points raised, one per item")
    participants: list[str] = Field(description="Display names of the people involved")
    period: str = Field(description="Time span the summary covers, e.g. '2026-08-01 to 2026-08-16'")
    citations: list[Citation] = Field(description="Excerpts the summary draws on")


class NoInfo(BaseModel):
    """The chat history cannot answer this. Use whenever the search tool returns
    NO_RELEVANT_HISTORY, when the excerpts do not actually address the question,
    or when the question is about the outside world rather than the chats."""

    reason: Literal["out_of_scope", "not_in_history"] = Field(
        description="out_of_scope: the question is not about the chat history at all "
        "(weather, general knowledge, math). not_in_history: a fair question about the "
        "chats, but nothing relevant was found."
    )
    message: str = Field(description="One sentence telling the user why, without guessing an answer")


class StudioDataAnswer(BaseModel):
    """An answer about the studio's live operational data — bookings, clients,
    halls, equipment, availability, revenue — taken from the Panorama Studio API."""

    answer: str = Field(
        description="The answer, stated directly, grounded only in what the API returned"
    )
    records: list[str] = Field(
        description="One line per record the answer rests on, e.g. "
        "'Booking 4821 · Hall Soft room · 2026-08-30 10:00-13:00 · Ivan Petrenko · paid 4500 UAH'"
    )
    tools_used: list[str] = Field(
        description="Names of the API tools called to get this, e.g. ['get_bookings']"
    )


# Each specialist gets only the shapes its domain can produce. Narrower unions
# are most of why routing to a specialist beats one agent holding every tool.
ArchiveResponse = Union[FactualAnswer, ConversationSummary, NoInfo]
BookingResponse = Union[StudioDataAnswer, NoInfo]

# Every shape the supervisor can return, for callers that must handle them all.
AgentResponse = Union[FactualAnswer, ConversationSummary, StudioDataAnswer, NoInfo]


class Route(BaseModel):
    """Which source can answer a question. The supervisor's only decision."""

    destination: Literal["archive", "bookings", "out_of_scope"] = Field(
        description=(
            "archive: the user's personal Telegram conversations — what people said, "
            "discussed, agreed, or sent in chats, groups and channels. "
            "bookings: Panorama Studio's live operational data — bookings, clients, "
            "halls, equipment, availability, schedules, payments, revenue, statistics. "
            "out_of_scope: anything else, such as weather, news, public figures, "
            "general knowledge, arithmetic, or coding help."
        )
    )
    reason: str = Field(description="One short sentence explaining the choice")
