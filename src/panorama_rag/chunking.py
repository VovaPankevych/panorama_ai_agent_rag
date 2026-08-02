"""Pure chunking: Telegram messages -> embeddable conversation chunks.

No I/O and no LangChain imports. The strategy is gap-bounded token packing:
messages are packed in time order up to a token target, with a hard break when
the silence between two messages exceeds a threshold. Parameters were chosen by
simulating over the real corpus — see the design spec.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime

import tiktoken

from .models import Chat, Chunk, IndexMessage

# text-embedding-3-* use cl100k_base.
_ENCODING = "cl100k_base"
_MODEL_MAX_TOKENS = 8192
_encoder = None


@dataclass(frozen=True)
class ChunkParams:
    target_tokens: int = 384
    overlap_tokens: int = 76
    hard_gap_seconds: int = 21600


def count_tokens(text: str) -> int:
    global _encoder
    if _encoder is None:
        _encoder = tiktoken.get_encoding(_ENCODING)
    return len(_encoder.encode(text))


def display_name(msg: IndexMessage) -> str:
    full = " ".join(x for x in (msg.sender_first_name, msg.sender_last_name) if x).strip()
    if full:
        return full
    if msg.sender_username:
        return "@" + msg.sender_username
    if msg.sender_id is not None:
        return f"user{msg.sender_id}"
    return "unknown"


def render_body(msg: IndexMessage) -> str:
    parts = []
    if msg.is_forwarded:
        parts.append("[fwd]")
    if msg.media_type:
        parts.append(f"[{msg.media_type}]")
    if msg.text:
        parts.append(msg.text)
    return " ".join(parts).strip()


def render_line(msg: IndexMessage) -> str:
    return f"[{msg.date:%m-%d %H:%M}] {display_name(msg)}: {render_body(msg)}"


def render_header(chat: Chat, start: datetime) -> str:
    title = chat.title or str(chat.id)
    return f"Chat: {title} ({chat.type}) · {start:%Y-%m-%d}"


def is_usable(msg: IndexMessage) -> bool:
    """Service messages and anything that renders to nothing are dropped."""
    if msg.is_service:
        return False
    return bool(render_body(msg))


def _tail(group: list[tuple[IndexMessage, int]], budget: int):
    """Longest suffix of `group` whose token total fits in `budget`.

    Whole messages only — a message is never truncated to fit the overlap.
    """
    tail: list[tuple[IndexMessage, int]] = []
    total = 0
    for item in reversed(group):
        if total + item[1] > budget:
            break
        tail.insert(0, item)
        total += item[1]
    return tail, total


def _build(chat: Chat, group: list[tuple[IndexMessage, int]]) -> Chunk:
    messages = [m for m, _ in group]
    header = render_header(chat, messages[0].date)
    text = "\n".join([header] + [render_line(m) for m in messages])
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    senders: list[str] = []
    for m in messages:
        name = display_name(m)
        if name not in senders:
            senders.append(name)

    metadata = {
        "chat_id": chat.id,
        "chat_type": chat.type,
        "chat_title": chat.title or "",
        "date_start": messages[0].date.isoformat(),
        "date_end": messages[-1].date.isoformat(),
        "date_start_ts": int(messages[0].date.timestamp()),
        "date_end_ts": int(messages[-1].date.timestamp()),
        "first_message_id": messages[0].message_id,
        "last_message_id": messages[-1].message_id,
        "n_messages": len(messages),
        "senders": ", ".join(senders),
        "has_media": any(m.media_type for m in messages),
        "content_hash": content_hash,
    }
    return Chunk(
        id=f"{chat.id}:{messages[0].message_id}:{messages[-1].message_id}",
        text=text,
        content_hash=content_hash,
        metadata=metadata,
    )


def chunk_chat(chat: Chat, messages: list[IndexMessage],
               params: ChunkParams) -> list[Chunk]:
    """Pack a chat's messages into chunks. Input must be in (date, id) order."""
    usable = [m for m in messages if is_usable(m)]
    if not usable:
        return []

    # The header is prepended after packing and is not counted against the
    # target (~18 tokens), matching the simulation the parameters were tuned on.
    line_budget = _MODEL_MAX_TOKENS - 64

    chunks: list[Chunk] = []
    cur: list[tuple[IndexMessage, int]] = []
    cur_tokens = 0
    prev_date = None

    for msg in usable:
        # Count the joining newline too, so the summed budget is a true upper
        # bound on the rendered body rather than ~7% under it.
        tokens = min(count_tokens(render_line(msg) + "\n"), line_budget)
        gap = (msg.date - prev_date).total_seconds() if prev_date else 0
        prev_date = msg.date

        if cur and (gap > params.hard_gap_seconds
                    or cur_tokens + tokens > params.target_tokens):
            chunks.append(_build(chat, cur))
            if gap > params.hard_gap_seconds:
                cur, cur_tokens = [], 0  # hard break: carry nothing across it
            else:
                cur, cur_tokens = _tail(cur, params.overlap_tokens)

        cur.append((msg, tokens))
        cur_tokens += tokens

    if cur:
        chunks.append(_build(chat, cur))
    return chunks
