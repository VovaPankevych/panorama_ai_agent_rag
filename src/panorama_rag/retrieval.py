"""Search edge over the Chroma collection that `index` writes.

No agent or model imports live here, so the search behaviour is testable without
an LLM.

**On the relevance floor.** The collection is indexed with an l2 space, so
`similarity_search_with_relevance_scores` returns `1 - distance/sqrt(2)` — a
score that is 1.0 for an exact match and goes *negative* for distant ones, not a
0-1 probability. Measured against the real corpus, the in-scope and out-of-scope
bands overlap: an English question about Ukrainian conversations scored 0.152
while "what is the weather in Kyiv today" scored 0.236, because the corpus is
Ukrainian and Kyiv genuinely appears in it. So the floor deliberately only trims
the absurd tail ("who is the president of France" scored -0.294); judging whether
excerpts actually answer the question is the model's job, not a number's. Scores
are passed through to the model so it can weigh them.
"""

import logging
import warnings
from dataclasses import dataclass
from datetime import datetime, timezone

log = logging.getLogger("panorama_rag.retrieval")

# Returned to the model when nothing clears the floor. The system prompt binds
# this exact string to a NoInfo response.
NO_RELEVANT_HISTORY = "NO_RELEVANT_HISTORY"


@dataclass(frozen=True)
class Hit:
    """One retrieved chunk with its relevance score.

    `id` is the chunk id (`chat_id:first:last`). Chroma returns it on the
    Document itself rather than inside metadata, so it is lifted out here.
    """

    id: str
    text: str
    score: float
    metadata: dict


def to_timestamp(value: str | None) -> int | None:
    """ISO date or datetime -> UTC unix seconds, matching `date_start_ts` metadata.

    Naive input is read as UTC: Telegram dates are stored tz-aware in UTC, and a
    model writing "2026-08-01" means the calendar day, not a local offset.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        log.warning("unparseable date %r, ignoring this bound", value)
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def build_filter(chat_id: int | None = None, after: str | None = None,
                 before: str | None = None) -> dict | None:
    """Chroma `where` clause. Returns None when nothing is constrained.

    Dates compare against `date_start_ts`, the int already written into chunk
    metadata by the chunker, so no server-side date parsing is needed.
    """
    clauses: list[dict] = []
    if chat_id is not None:
        clauses.append({"chat_id": chat_id})
    after_ts, before_ts = to_timestamp(after), to_timestamp(before)
    if after_ts is not None:
        clauses.append({"date_start_ts": {"$gte": after_ts}})
    if before_ts is not None:
        clauses.append({"date_start_ts": {"$lte": before_ts}})

    if not clauses:
        return None
    if len(clauses) == 1:
        return clauses[0]
    return {"$and": clauses}


async def search(store, query: str, *, k: int, min_relevance: float,
                 chat_id: int | None = None, after: str | None = None,
                 before: str | None = None) -> list[Hit]:
    """Semantic search, filtered by metadata and trimmed at the relevance floor.

    Async so the agent's event loop is never blocked on network I/O — the
    bookings side is async by necessity (MCP), and a half-async agent would
    still stall the loop.
    """
    where = build_filter(chat_id, after, before)
    kwargs = {"filter": where} if where else {}
    with warnings.catch_warnings():
        # langchain_core warns whenever a score falls outside [0, 1], which is
        # routine here (see the module docstring) — and it renders every
        # retrieved Document into the warning text, spilling private message
        # content into stderr and any log that captures warnings. Suppressed
        # narrowly, by message, so unrelated warnings still surface.
        warnings.filterwarnings("ignore", message="Relevance scores must be between")
        scored = await store.asimilarity_search_with_relevance_scores(query, k=k, **kwargs)
    hits = [
        Hit(id=doc.id or "", text=doc.page_content, score=score, metadata=doc.metadata)
        for doc, score in scored
        if score >= min_relevance
    ]
    log.info("search %r -> %s/%s hits above %.2f", query[:60], len(hits), len(scored),
             min_relevance)
    # Every score, including the ones cut — this is the calibration view.
    log.debug("scores: %s", [round(score, 3) for _, score in scored])
    return hits


def format_hits(hits: list[Hit]) -> str:
    """Render hits for the model, each headed by the fields a Citation needs."""
    if not hits:
        return NO_RELEVANT_HISTORY

    blocks = []
    for hit in hits:
        md = hit.metadata
        blocks.append(
            f"--- chunk_id={hit.id} relevance={hit.score:.3f}\n"
            f"chat_title={md.get('chat_title') or md.get('chat_id')}\n"
            f"chat_id={md.get('chat_id')}\n"
            f"period={md.get('date_start')} to {md.get('date_end')}\n"
            f"senders={md.get('senders')}\n\n"
            f"{hit.text}"
        )
    return "\n\n".join(blocks)
