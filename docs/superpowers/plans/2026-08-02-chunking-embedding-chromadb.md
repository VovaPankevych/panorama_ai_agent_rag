# Chunking, Embedding & ChromaDB Indexing — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the 25,201 Telegram messages already in Supabase Postgres into ~3,790 retrievable vector chunks in Chroma Cloud, via an idempotent `panorama-rag index` command.

**Architecture:** Mirrors the existing ingestion layer — a pure core (`chunking.py`, no I/O and no LangChain imports) with I/O isolated at the edges (`embedding.py`, `vectorstore.py`) and one orchestrator (`indexer.py`). Chunks are built by gap-bounded token packing over chat messages, identified deterministically, and content-hashed so re-runs never re-embed unchanged text.

**Tech Stack:** Python 3.12, LangChain (`langchain-openai`, `langchain-chroma`), OpenAI `text-embedding-3-large`, Chroma Cloud, `tiktoken`, asyncpg, pytest.

**Spec:** `docs/superpowers/specs/2026-08-02-chunking-embedding-chromadb-design.md`

## Global Constraints

- Chunk parameters, verbatim from spec §3: `CHUNK_TARGET_TOKENS=384`, `CHUNK_OVERLAP_TOKENS=76`, `CHUNK_HARD_GAP_SECONDS=21600` (6h).
- Embedding model `text-embedding-3-large` at `3072` dimensions.
- Token counting uses `tiktoken.get_encoding("cl100k_base")` — never estimate from character counts (Cyrillic is ~1 token/char).
- Chroma metadata values must be `str` / `int` / `float` / `bool`. **No `None`, no lists.** Every metadata field is always populated.
- Overlap is carried **only** across soft (size-driven) breaks, never across hard (gap-driven) breaks. Overlap carries whole messages only; a message is never truncated to fit.
- Upsert must always precede delete, so a crash never leaves a hole in the index.
- `add_documents` must be batched manually at `CHROMA_UPSERT_BATCH=100` — `langchain_chroma`'s `add_texts` does not split against the server max batch size (unlike `from_texts`/`update_documents`).
- Do **not** add the `langchain` meta-package or `langchain-text-splitters`.
- Follow existing repo conventions: `log = logging.getLogger("panorama_rag.<module>")`, per-chat `try/except` + `log.exception` + continue, tests import from `tests.fakes`.

**Refinement vs the spec:** the spec says the chunker emits `langchain_core.documents.Document`. Implement it as emitting a plain frozen `Chunk` dataclass instead, converted to `Document` at the `vectorstore.py` boundary. Same architecture and same LangChain storage path, but `chunking.py` keeps **zero** third-party imports beyond `tiktoken`, so its tests need no LangChain installed. This is the only intentional deviation.

---

### Task 1: Dependencies, configuration, and the indexing message model

**Files:**
- Modify: `pyproject.toml`
- Modify: `src/panorama_rag/config.py:20-34`
- Modify: `src/panorama_rag/models.py`
- Modify: `.env.example`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `Settings` fields: `openai_api_key: str | None`, `embedding_model: str`, `embedding_dimensions: int`, `chroma_api_key: str | None`, `chroma_tenant: str | None`, `chroma_database: str | None`, `chroma_collection: str`, `chunk_target_tokens: int`, `chunk_overlap_tokens: int`, `chunk_hard_gap_seconds: int`, `embed_batch_size: int`, `chroma_upsert_batch: int`, `openai_max_retries: int`
  - `models.IndexMessage` — frozen dataclass, fields listed in Step 3
  - `models.Chunk` — frozen dataclass with `id: str`, `text: str`, `content_hash: str`, `metadata: dict`

- [x] **Step 1: Add dependencies**

```bash
uv add langchain-openai langchain-chroma tiktoken
```

Expected: resolves `langchain-openai>=1.4`, `langchain-chroma>=1.1`, pulling `langchain-core` and `chromadb` transitively. Verify none of `langchain`, `langchain-text-splitters` appear as direct dependencies in `pyproject.toml`.

- [x] **Step 2: Write the failing config test**

Add to `tests/test_config.py`:

```python
def test_indexing_defaults():
    from panorama_rag.config import Settings

    s = Settings(_env_file=None)
    assert s.embedding_model == "text-embedding-3-large"
    assert s.embedding_dimensions == 3072
    assert s.chroma_collection == "tg_chunks"
    assert s.chunk_target_tokens == 384
    assert s.chunk_overlap_tokens == 76
    assert s.chunk_hard_gap_seconds == 21600
    assert s.embed_batch_size == 128
    assert s.chroma_upsert_batch == 100
    assert s.openai_max_retries == 5
```

- [x] **Step 3: Run the test to verify it fails**

Run: `uv run pytest tests/test_config.py::test_indexing_defaults -v`
Expected: FAIL — `AttributeError: 'Settings' object has no attribute 'embedding_model'`

- [x] **Step 4: Add the settings**

In `src/panorama_rag/config.py`, after the existing `# Tuning` block and before the client-identity block:

```python
    # Embeddings (OpenAI)
    openai_api_key: str | None = None
    embedding_model: str = "text-embedding-3-large"
    embedding_dimensions: int = 3072
    embed_batch_size: int = 128
    openai_max_retries: int = 5

    # Vector store (Chroma Cloud)
    chroma_api_key: str | None = None
    chroma_tenant: str | None = None
    chroma_database: str | None = None
    chroma_collection: str = "tg_chunks"
    chroma_upsert_batch: int = 100

    # Chunking — values measured against the real corpus, see the design spec
    chunk_target_tokens: int = 384
    chunk_overlap_tokens: int = 76
    chunk_hard_gap_seconds: int = 21600  # 6 hours
```

- [x] **Step 5: Run the test to verify it passes**

Run: `uv run pytest tests/test_config.py -v`
Expected: PASS

- [x] **Step 6: Add the models**

Append to `src/panorama_rag/models.py`:

```python
@dataclass(frozen=True)
class IndexMessage:
    """A message joined to its sender's profile, ready for chunking."""

    message_id: int
    date: datetime
    sender_id: int | None
    sender_first_name: str | None
    sender_last_name: str | None
    sender_username: str | None
    text: str
    media_type: str | None
    is_forwarded: bool
    is_service: bool


@dataclass(frozen=True)
class Chunk:
    """One rendered, embeddable unit of conversation."""

    id: str
    text: str
    content_hash: str
    metadata: dict
```

- [x] **Step 7: Extend `.env.example`**

Append:

```
# --- Indexing (chunking / embeddings / vector store) ---

# OpenAI API key used for embeddings. NOTE: indexing sends message text to OpenAI.
OPENAI_API_KEY=
EMBEDDING_MODEL=text-embedding-3-large
# 3-large supports Matryoshka truncation; 1536 halves payload and storage.
EMBEDDING_DIMENSIONS=3072
EMBED_BATCH_SIZE=128
OPENAI_MAX_RETRIES=5

# Chroma Cloud
CHROMA_API_KEY=
CHROMA_TENANT=
CHROMA_DATABASE=
CHROMA_COLLECTION=tg_chunks
CHROMA_UPSERT_BATCH=100

# Chunking — measured defaults, see docs/superpowers/specs/2026-08-02-*.md
CHUNK_TARGET_TOKENS=384
CHUNK_OVERLAP_TOKENS=76
CHUNK_HARD_GAP_SECONDS=21600
```

- [x] **Step 8: Run the full suite and commit**

Run: `uv run pytest -q`
Expected: all existing tests still pass.

```bash
git add pyproject.toml uv.lock src/panorama_rag/config.py src/panorama_rag/models.py .env.example tests/test_config.py
git commit -m "feat: add indexing config, models, and LangChain dependencies"
```

---

### Task 2: Pure chunker

**Files:**
- Create: `src/panorama_rag/chunking.py`
- Modify: `tests/fakes.py`
- Test: `tests/test_chunking.py`

**Interfaces:**
- Consumes: `models.IndexMessage`, `models.Chunk`, `models.Chat` (from Task 1 and existing code).
- Produces:
  - `display_name(msg: IndexMessage) -> str`
  - `render_body(msg: IndexMessage) -> str`
  - `render_line(msg: IndexMessage) -> str`
  - `render_header(chat: Chat, start: datetime) -> str`
  - `is_usable(msg: IndexMessage) -> bool`
  - `count_tokens(text: str) -> int`
  - `ChunkParams(target_tokens: int, overlap_tokens: int, hard_gap_seconds: int)` — frozen dataclass
  - `chunk_chat(chat: Chat, messages: list[IndexMessage], params: ChunkParams) -> list[Chunk]`

- [x] **Step 1: Add the message factory to `tests/fakes.py`**

Append:

```python
def make_index_message(**overrides):
    """A stand-in for models.IndexMessage with plain-text defaults."""
    from datetime import datetime, timezone

    from panorama_rag.models import IndexMessage

    base = dict(
        message_id=1,
        date=datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc),
        sender_id=7,
        sender_first_name="Anton",
        sender_last_name=None,
        sender_username="anton",
        text="hello",
        media_type=None,
        is_forwarded=False,
        is_service=False,
    )
    base.update(overrides)
    return IndexMessage(**base)


def make_chat(**overrides):
    from panorama_rag.models import Chat

    base = dict(id=-100, type="group", title="Panorama Team",
                username="panorama", members_count=10)
    base.update(overrides)
    return Chat(**base)
```

- [x] **Step 2: Write the failing tests**

Create `tests/test_chunking.py`:

```python
from datetime import datetime, timedelta, timezone

from panorama_rag import chunking
from panorama_rag.chunking import ChunkParams
from tests.fakes import make_chat, make_index_message

DT = datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc)
PARAMS = ChunkParams(target_tokens=384, overlap_tokens=76, hard_gap_seconds=21600)


def seq(n, *, start=DT, step_seconds=60, text="hello there friend", id_start=1, **kw):
    """n messages, `step_seconds` apart, ids id_start..id_start+n-1."""
    return [
        make_index_message(
            message_id=id_start + i, date=start + timedelta(seconds=i * step_seconds),
            text=text, **kw,
        )
        for i in range(n)
    ]


# --- display names ---

def test_display_name_prefers_full_name():
    m = make_index_message(sender_first_name="Anton", sender_last_name="K")
    assert chunking.display_name(m) == "Anton K"


def test_display_name_falls_back_to_username():
    m = make_index_message(sender_first_name=None, sender_last_name=None,
                           sender_username="anton")
    assert chunking.display_name(m) == "@anton"


def test_display_name_falls_back_to_user_id():
    m = make_index_message(sender_first_name=None, sender_last_name=None,
                           sender_username=None, sender_id=42)
    assert chunking.display_name(m) == "user42"


def test_display_name_unknown_when_no_sender():
    m = make_index_message(sender_first_name=None, sender_last_name=None,
                           sender_username=None, sender_id=None)
    assert chunking.display_name(m) == "unknown"


# --- rendering ---

def test_render_body_plain():
    assert chunking.render_body(make_index_message(text="hi")) == "hi"


def test_render_body_media_placeholder():
    m = make_index_message(text="", media_type="photo")
    assert chunking.render_body(m) == "[photo]"


def test_render_body_media_with_caption():
    m = make_index_message(text="look", media_type="photo")
    assert chunking.render_body(m) == "[photo] look"


def test_render_body_forwarded_prefix():
    m = make_index_message(text="news", is_forwarded=True)
    assert chunking.render_body(m) == "[fwd] news"


def test_render_line_includes_date_and_sender():
    m = make_index_message(text="hi", date=DT)
    assert chunking.render_line(m) == "[07-14 18:00] Anton: hi"


def test_render_header():
    chat = make_chat(title="Panorama Team", type="group")
    assert chunking.render_header(chat, DT) == "Chat: Panorama Team (group) · 2026-07-14"


def test_render_header_falls_back_to_id_when_title_missing():
    chat = make_chat(title=None, id=-100)
    assert chunking.render_header(chat, DT) == "Chat: -100 (group) · 2026-07-14"


# --- eligibility ---

def test_service_messages_are_not_usable():
    assert chunking.is_usable(make_index_message(is_service=True)) is False


def test_empty_message_without_media_is_not_usable():
    assert chunking.is_usable(make_index_message(text="", media_type=None)) is False


def test_empty_message_with_media_is_usable():
    assert chunking.is_usable(make_index_message(text="", media_type="photo")) is True


# --- packing ---

def test_single_message_chat_yields_one_chunk():
    chunks = chunk(seq(1))
    assert len(chunks) == 1
    assert chunks[0].metadata["n_messages"] == 1


def test_empty_chat_yields_no_chunks():
    assert chunk([]) == []


def test_all_service_messages_yields_no_chunks():
    assert chunk(seq(5, is_service=True)) == []


def chunk(messages, params=PARAMS):
    return chunking.chunk_chat(make_chat(), messages, params)


def test_packing_respects_target_tokens():
    chunks = chunk(seq(200))
    for c in chunks:
        body = "\n".join(c.text.split("\n")[1:])  # drop the header line
        assert chunking.count_tokens(body) <= PARAMS.target_tokens


def test_hard_gap_forces_a_break():
    msgs = seq(2) + seq(2, start=DT + timedelta(hours=12), id_start=3)
    chunks = chunk(msgs)
    assert len(chunks) == 2
    assert chunks[0].metadata["n_messages"] == 2
    assert chunks[1].metadata["n_messages"] == 2


def test_overlap_carried_across_soft_break():
    chunks = chunk(seq(200))
    assert len(chunks) > 1
    first_last_id = chunks[0].metadata["last_message_id"]
    second_first_id = chunks[1].metadata["first_message_id"]
    assert second_first_id <= first_last_id  # the tail was carried forward


def test_overlap_not_carried_across_hard_break():
    # 60 messages, then a 12h silence, then 60 more starting at id 100
    a = seq(60)
    b = seq(60, start=DT + timedelta(hours=12), id_start=100)
    chunks = chunk(a + b)
    boundary = next(i for i, c in enumerate(chunks)
                    if c.metadata["first_message_id"] >= 100)
    assert chunks[boundary].metadata["first_message_id"] == 100
    # nothing from before the gap leaked forward
    assert chunks[boundary - 1].metadata["last_message_id"] < 100


def test_oversized_single_message_is_not_split():
    big = "слово " * 2000
    chunks = chunk([make_index_message(message_id=1, text=big)])
    assert len(chunks) == 1
    assert chunks[0].metadata["n_messages"] == 1


# --- identity and metadata ---

def test_chunk_id_is_deterministic_and_derived_from_message_range():
    chunks = chunk(seq(3))
    assert chunks[0].id == "-100:1:3"


def test_chunking_is_deterministic():
    a = chunk(seq(50))
    b = chunk(seq(50))
    assert [c.id for c in a] == [c.id for c in b]
    assert [c.content_hash for c in a] == [c.content_hash for c in b]


def test_content_hash_changes_when_text_changes():
    a = chunk(seq(3, text="hello"))
    b = chunk(seq(3, text="goodbye"))
    assert a[0].content_hash != b[0].content_hash


def test_metadata_has_no_none_or_list_values():
    for c in chunk(seq(50)):
        for key, value in c.metadata.items():
            assert value is not None, key
            assert isinstance(value, (str, int, float, bool)), key


def test_metadata_fields():
    c = chunk(seq(3))[0]
    md = c.metadata
    assert md["chat_id"] == -100
    assert md["chat_type"] == "group"
    assert md["chat_title"] == "Panorama Team"
    assert md["first_message_id"] == 1
    assert md["last_message_id"] == 3
    assert md["n_messages"] == 3
    assert md["senders"] == "Anton"
    assert md["has_media"] is False
    assert md["date_start_ts"] == int(DT.timestamp())
    assert md["content_hash"] == c.content_hash


def test_metadata_chat_title_empty_string_when_null():
    chunks = chunking.chunk_chat(make_chat(title=None), seq(2), PARAMS)
    assert chunks[0].metadata["chat_title"] == ""


def test_metadata_has_media_true_when_any_message_has_media():
    msgs = seq(2) + [make_index_message(message_id=3, text="", media_type="voice",
                                        date=DT + timedelta(seconds=120))]
    assert chunk(msgs)[0].metadata["has_media"] is True


def test_metadata_senders_lists_unique_names_in_first_appearance_order():
    msgs = [
        make_index_message(message_id=1, date=DT, sender_first_name="Anton"),
        make_index_message(message_id=2, date=DT + timedelta(seconds=60),
                           sender_first_name="Vlad"),
        make_index_message(message_id=3, date=DT + timedelta(seconds=120),
                           sender_first_name="Anton"),
    ]
    assert chunk(msgs)[0].metadata["senders"] == "Anton, Vlad"


def test_header_present_in_chunk_text():
    c = chunk(seq(2))[0]
    assert c.text.startswith("Chat: Panorama Team (group) · 2026-07-14\n")
```

- [x] **Step 3: Run the tests to verify they fail**

Run: `uv run pytest tests/test_chunking.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_rag.chunking'`

- [x] **Step 4: Implement the chunker**

Create `src/panorama_rag/chunking.py`:

```python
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
        tokens = min(count_tokens(render_line(msg)), line_budget)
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
```

- [x] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_chunking.py -v`
Expected: PASS.

- [x] **Step 6: Commit**

```bash
git add src/panorama_rag/chunking.py tests/test_chunking.py tests/fakes.py
git commit -m "feat: add pure gap-bounded chunker for chat messages"
```

---

### Task 3: Postgres read layer for indexing

**Files:**
- Modify: `src/panorama_rag/db.py`
- Test: `tests/test_db_index_reads.py`

**Interfaces:**
- Consumes: `models.Chat`, `models.IndexMessage`.
- Produces:
  - `async fetch_index_chats(conn) -> list[Chat]`
  - `async fetch_index_messages(conn, chat_id: int) -> list[IndexMessage]`

- [x] **Step 1: Write the failing test**

Create `tests/test_db_index_reads.py`. It runs against a live Postgres only, matching the existing `tests/test_db_upsert.py` convention:

```python
import os
from datetime import datetime, timezone

import asyncpg
import pytest

from panorama_rag import db

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")


@pytest.fixture
async def conn():
    c = await asyncpg.connect(DSN)
    await db.apply_schema(c)
    await c.execute("DELETE FROM tg_messages; DELETE FROM tg_sync_state; "
                    "DELETE FROM tg_senders; DELETE FROM tg_chats;")
    yield c
    await c.close()


async def test_fetch_index_messages_joins_sender_and_orders_by_date(conn):
    from panorama_rag.models import Chat, Message, Sender

    await db.upsert_chats(conn, [Chat(id=-100, type="group", title="G",
                                      username=None, members_count=3)])
    await db.upsert_senders(conn, [Sender(id=7, username="anton", first_name="Anton",
                                          last_name="K", is_bot=False)])
    t0 = datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 7, 14, 18, 5, tzinfo=timezone.utc)
    await db.upsert_messages(conn, [
        Message(chat_id=-100, message_id=2, sender_id=7, date=t1, edit_date=None,
                text="second", reply_to_message_id=None, forward_origin=None,
                media_type=None, media_file_id=None, is_service=False),
        Message(chat_id=-100, message_id=1, sender_id=7, date=t0, edit_date=None,
                text="first", reply_to_message_id=None, forward_origin="<forwarded>",
                media_type="photo", media_file_id="1", is_service=False),
    ])

    rows = await db.fetch_index_messages(conn, -100)
    assert [r.message_id for r in rows] == [1, 2]
    assert rows[0].sender_first_name == "Anton"
    assert rows[0].sender_last_name == "K"
    assert rows[0].sender_username == "anton"
    assert rows[0].media_type == "photo"
    assert rows[0].is_forwarded is True
    assert rows[1].is_forwarded is False


async def test_fetch_index_chats(conn):
    from panorama_rag.models import Chat

    await db.upsert_chats(conn, [Chat(id=-100, type="group", title="G",
                                      username="g", members_count=3)])
    chats = await db.fetch_index_chats(conn)
    assert [c.id for c in chats] == [-100]
    assert chats[0].type == "group"
```

- [x] **Step 2: Run the test to verify it fails**

Run: `TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:55432/postgres uv run pytest tests/test_db_index_reads.py -v`
(Start a throwaway Postgres first per the README: `docker run --rm -d --name pg-test -e POSTGRES_PASSWORD=postgres -p 55432:5432 postgres:16`)
Expected: FAIL — `AttributeError: module 'panorama_rag.db' has no attribute 'fetch_index_messages'`

- [x] **Step 3: Implement the reads**

Add to `src/panorama_rag/db.py`, importing `Chunk`-free names — extend the existing import line to `from .models import Chat, IndexMessage, Message, Sender`:

```python
async def fetch_index_chats(conn: asyncpg.Connection) -> list[Chat]:
    rows = await conn.fetch(
        "SELECT id, type, title, username, members_count FROM tg_chats ORDER BY id"
    )
    return [
        Chat(id=r["id"], type=r["type"], title=r["title"],
             username=r["username"], members_count=r["members_count"])
        for r in rows
    ]


async def fetch_index_messages(conn: asyncpg.Connection, chat_id: int) -> list[IndexMessage]:
    """All of a chat's messages in chronological order, joined to sender profiles."""
    rows = await conn.fetch(
        """
        SELECT m.message_id, m.date, m.sender_id, m.text, m.media_type,
               m.forward_origin, m.is_service,
               s.first_name, s.last_name, s.username
        FROM tg_messages m
        LEFT JOIN tg_senders s ON s.id = m.sender_id
        WHERE m.chat_id = $1
        ORDER BY m.date, m.message_id
        """,
        chat_id,
    )
    return [
        IndexMessage(
            message_id=r["message_id"],
            date=r["date"],
            sender_id=r["sender_id"],
            sender_first_name=r["first_name"],
            sender_last_name=r["last_name"],
            sender_username=r["username"],
            text=r["text"] or "",
            media_type=r["media_type"],
            is_forwarded=r["forward_origin"] is not None,
            is_service=r["is_service"],
        )
        for r in rows
    ]
```

- [x] **Step 4: Run the test to verify it passes**

Run: `TEST_DATABASE_URL=... uv run pytest tests/test_db_index_reads.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add src/panorama_rag/db.py tests/test_db_index_reads.py
git commit -m "feat: add chronological chat/message reads for indexing"
```

---

### Task 4: Embeddings factory

**Files:**
- Create: `src/panorama_rag/embedding.py`
- Test: `tests/test_embedding.py`

**Interfaces:**
- Consumes: `config.Settings`.
- Produces: `build_embeddings(settings: Settings) -> OpenAIEmbeddings`

- [x] **Step 1: Write the failing test**

Create `tests/test_embedding.py`:

```python
import pytest

from panorama_rag.config import Settings
from panorama_rag.embedding import build_embeddings


def test_build_embeddings_passes_config_through():
    s = Settings(_env_file=None, openai_api_key="sk-test",
                 embedding_model="text-embedding-3-large",
                 embedding_dimensions=3072, embed_batch_size=128,
                 openai_max_retries=5)
    emb = build_embeddings(s)
    assert emb.model == "text-embedding-3-large"
    assert emb.dimensions == 3072
    assert emb.chunk_size == 128
    assert emb.max_retries == 5


def test_build_embeddings_requires_api_key():
    s = Settings(_env_file=None, openai_api_key=None)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        build_embeddings(s)
```

- [x] **Step 2: Run the test to verify it fails**

Run: `uv run pytest tests/test_embedding.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_rag.embedding'`

- [x] **Step 3: Implement**

Create `src/panorama_rag/embedding.py`:

```python
"""OpenAI embeddings edge.

One narrow surface so swapping to a local model later is a new implementation
of `build_embeddings`, not a rewrite of the indexer.
"""

from langchain_openai import OpenAIEmbeddings

from .config import Settings


def build_embeddings(settings: Settings) -> OpenAIEmbeddings:
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is required for indexing (see .env.example)")
    return OpenAIEmbeddings(
        model=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
        api_key=settings.openai_api_key,
        chunk_size=settings.embed_batch_size,
        max_retries=settings.openai_max_retries,
    )
```

- [x] **Step 4: Run the test to verify it passes**

Run: `uv run pytest tests/test_embedding.py -v`
Expected: PASS. If `emb.model` is not exposed under that attribute name in the installed `langchain-openai`, inspect with `uv run python -c "from langchain_openai import OpenAIEmbeddings; print(OpenAIEmbeddings.model_fields.keys())"` and adjust the assertions to the real field names — do not change the constructor arguments.

- [x] **Step 5: Commit**

```bash
git add src/panorama_rag/embedding.py tests/test_embedding.py
git commit -m "feat: add OpenAI embeddings factory"
```

---

### Task 5: Chroma Cloud vector store

**Files:**
- Create: `src/panorama_rag/vectorstore.py`
- Modify: `tests/fakes.py`
- Test: `tests/test_vectorstore.py`

**Interfaces:**
- Consumes: `config.Settings`, `models.Chunk`.
- Produces:
  - `build_store(settings: Settings, embeddings) -> Chroma`
  - `verify_collection(store, settings: Settings) -> None`
  - `existing_hashes(store, chat_id: int) -> dict[str, str]`
  - `diff(chunks: list[Chunk], existing: dict[str, str]) -> tuple[list[Chunk], list[str]]`
  - `upsert_chunks(store, chunks: list[Chunk], batch_size: int) -> None`
  - `delete_ids(store, ids: list[str], batch_size: int) -> None`

**Note:** `langchain_chroma.Chroma` accepts `chroma_cloud_api_key` / `tenant` / `database` directly and builds the `chromadb.CloudClient` internally — do not construct one by hand.

- [x] **Step 1: Add a fake store to `tests/fakes.py`**

Append:

```python
class FakeStore:
    """In-memory stand-in for langchain_chroma.Chroma.

    Records call order so tests can assert upsert-before-delete.
    """

    def __init__(self, collection_metadata=None):
        self.docs = {}  # id -> (page_content, metadata)
        self.calls = []  # ("add", n) / ("delete", n)
        self._collection = SimpleNamespace(metadata=collection_metadata)

    def get(self, where=None, include=None):
        ids, metadatas = [], []
        for doc_id, (_text, md) in self.docs.items():
            if where and md.get("chat_id") != where.get("chat_id"):
                continue
            ids.append(doc_id)
            metadatas.append(md)
        return {"ids": ids, "metadatas": metadatas}

    def add_documents(self, documents, ids=None):
        self.calls.append(("add", len(documents)))
        for doc, doc_id in zip(documents, ids):
            self.docs[doc_id] = (doc.page_content, doc.metadata)
        return list(ids)

    def delete(self, ids=None):
        self.calls.append(("delete", len(ids)))
        for doc_id in ids:
            self.docs.pop(doc_id, None)
```

- [x] **Step 2: Write the failing tests**

Create `tests/test_vectorstore.py`:

```python
import pytest

from panorama_rag import vectorstore
from panorama_rag.config import Settings
from panorama_rag.models import Chunk
from tests.fakes import FakeStore


def mk(chunk_id, content_hash, chat_id=-100):
    return Chunk(id=chunk_id, text="text", content_hash=content_hash,
                 metadata={"chat_id": chat_id, "content_hash": content_hash})


def test_diff_marks_new_chunks_for_upsert():
    to_upsert, stale = vectorstore.diff([mk("a", "h1")], {})
    assert [c.id for c in to_upsert] == ["a"]
    assert stale == []


def test_diff_skips_unchanged_chunks():
    to_upsert, stale = vectorstore.diff([mk("a", "h1")], {"a": "h1"})
    assert to_upsert == []
    assert stale == []


def test_diff_marks_changed_chunks_for_upsert():
    to_upsert, stale = vectorstore.diff([mk("a", "h2")], {"a": "h1"})
    assert [c.id for c in to_upsert] == ["a"]


def test_diff_marks_missing_chunks_as_stale():
    to_upsert, stale = vectorstore.diff([mk("a", "h1")], {"a": "h1", "b": "h9"})
    assert to_upsert == []
    assert stale == ["b"]


def test_existing_hashes_reads_content_hash_by_chat():
    store = FakeStore()
    store.docs = {
        "-100:1:3": ("t", {"chat_id": -100, "content_hash": "h1"}),
        "-200:1:3": ("t", {"chat_id": -200, "content_hash": "h2"}),
    }
    assert vectorstore.existing_hashes(store, -100) == {"-100:1:3": "h1"}


def test_upsert_batches_at_the_configured_size():
    store = FakeStore()
    chunks = [mk(f"c{i}", f"h{i}") for i in range(250)]
    vectorstore.upsert_chunks(store, chunks, batch_size=100)
    assert [n for kind, n in store.calls if kind == "add"] == [100, 100, 50]
    assert len(store.docs) == 250


def test_upsert_noop_on_empty():
    store = FakeStore()
    vectorstore.upsert_chunks(store, [], batch_size=100)
    assert store.calls == []


def test_delete_batches_and_noops_on_empty():
    store = FakeStore()
    store.docs = {f"c{i}": ("t", {"chat_id": -100}) for i in range(150)}
    vectorstore.delete_ids(store, [f"c{i}" for i in range(150)], batch_size=100)
    assert [n for kind, n in store.calls if kind == "delete"] == [100, 50]
    vectorstore.delete_ids(store, [], batch_size=100)
    assert len([c for c in store.calls if c[0] == "delete"]) == 2


def test_verify_collection_accepts_matching_model():
    s = Settings(_env_file=None, embedding_model="text-embedding-3-large",
                 embedding_dimensions=3072)
    store = FakeStore(collection_metadata={"embedding_model": "text-embedding-3-large",
                                           "embedding_dimensions": 3072})
    vectorstore.verify_collection(store, s)  # must not raise


def test_verify_collection_rejects_model_mismatch():
    s = Settings(_env_file=None, embedding_model="text-embedding-3-large",
                 embedding_dimensions=3072)
    store = FakeStore(collection_metadata={"embedding_model": "text-embedding-3-small",
                                           "embedding_dimensions": 1536})
    with pytest.raises(RuntimeError, match="embedding model"):
        vectorstore.verify_collection(store, s)


def test_verify_collection_tolerates_missing_metadata():
    s = Settings(_env_file=None)
    vectorstore.verify_collection(FakeStore(collection_metadata=None), s)  # must not raise
```

- [x] **Step 3: Run the tests to verify they fail**

Run: `uv run pytest tests/test_vectorstore.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_rag.vectorstore'`

- [x] **Step 4: Implement**

Create `src/panorama_rag/vectorstore.py`:

```python
"""Chroma Cloud edge: collection wiring, hash diffing, batched upsert/delete."""

import logging

from langchain_chroma import Chroma
from langchain_core.documents import Document

from .config import Settings
from .models import Chunk

log = logging.getLogger("panorama_rag.vectorstore")


def build_store(settings: Settings, embeddings) -> Chroma:
    missing = [
        name for name, value in (
            ("CHROMA_API_KEY", settings.chroma_api_key),
            ("CHROMA_TENANT", settings.chroma_tenant),
            ("CHROMA_DATABASE", settings.chroma_database),
        ) if not value
    ]
    if missing:
        raise RuntimeError(
            f"{', '.join(missing)} required for indexing (see .env.example)"
        )
    return Chroma(
        collection_name=settings.chroma_collection,
        embedding_function=embeddings,
        chroma_cloud_api_key=settings.chroma_api_key,
        tenant=settings.chroma_tenant,
        database=settings.chroma_database,
        collection_metadata={
            "embedding_model": settings.embedding_model,
            "embedding_dimensions": settings.embedding_dimensions,
        },
    )


def verify_collection(store, settings: Settings) -> None:
    """Fail loudly if the collection was built with a different embedding model.

    A model or dimension change produces vectors incompatible with those already
    stored, and the content hash cannot detect it.
    """
    metadata = getattr(store._collection, "metadata", None) or {}
    stored_model = metadata.get("embedding_model")
    stored_dims = metadata.get("embedding_dimensions")
    if stored_model is None and stored_dims is None:
        log.warning("collection %r has no embedding metadata; skipping model check",
                    settings.chroma_collection)
        return
    if (stored_model, stored_dims) != (settings.embedding_model,
                                       settings.embedding_dimensions):
        raise RuntimeError(
            f"Collection {settings.chroma_collection!r} was built with embedding model "
            f"{stored_model!r} at {stored_dims} dimensions, but config asks for "
            f"{settings.embedding_model!r} at {settings.embedding_dimensions}. "
            "Vectors would be incompatible. Use a new CHROMA_COLLECTION, or wipe the "
            "collection and re-run with --rebuild."
        )


def existing_hashes(store, chat_id: int) -> dict[str, str]:
    """Chunk id -> stored content hash, for one chat.

    `include` is metadatas-only on purpose: the diff needs ids and hashes, and
    pulling documents and 3072-dimension vectors would dominate the run time.
    """
    result = store.get(where={"chat_id": chat_id}, include=["metadatas"])
    return {
        doc_id: (metadata or {}).get("content_hash")
        for doc_id, metadata in zip(result["ids"], result["metadatas"])
    }


def diff(chunks: list[Chunk], existing: dict[str, str]) -> tuple[list[Chunk], list[str]]:
    """Split into (chunks needing embedding, stale ids to delete)."""
    desired_ids = {c.id for c in chunks}
    to_upsert = [c for c in chunks if existing.get(c.id) != c.content_hash]
    stale = [doc_id for doc_id in existing if doc_id not in desired_ids]
    return to_upsert, stale


def _batches(items: list, size: int):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def upsert_chunks(store, chunks: list[Chunk], batch_size: int) -> None:
    """Embed and store. Batched manually: langchain_chroma's add_texts does not
    split against the server's max batch size the way from_texts does."""
    for batch in _batches(chunks, batch_size):
        store.add_documents(
            documents=[Document(page_content=c.text, metadata=c.metadata)
                       for c in batch],
            ids=[c.id for c in batch],
        )


def delete_ids(store, ids: list[str], batch_size: int) -> None:
    for batch in _batches(ids, batch_size):
        store.delete(ids=batch)
```

- [x] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_vectorstore.py -v`
Expected: PASS

- [x] **Step 6: Commit**

```bash
git add src/panorama_rag/vectorstore.py tests/test_vectorstore.py tests/fakes.py
git commit -m "feat: add Chroma Cloud store with hash diffing and batched upsert"
```

---

### Task 6: Indexer orchestrator, CLI command, and docs

**Files:**
- Create: `src/panorama_rag/indexer.py`
- Modify: `src/panorama_rag/cli.py:14-28` (parser), `:137-150` (dispatch)
- Modify: `README.md`
- Test: `tests/test_indexer.py`

**Interfaces:**
- Consumes: `chunking.chunk_chat`, `chunking.ChunkParams`, `vectorstore.{existing_hashes,diff,upsert_chunks,delete_ids}`, `db.{fetch_index_chats,fetch_index_messages}`.
- Produces:
  - `IndexStats(chunks: int, upserted: int, skipped: int, deleted: int)` — frozen dataclass with `__add__`
  - `async index_chat(reader, store, chat, params, *, batch_size, dry_run=False, rebuild=False, on_sample=None) -> IndexStats`
  - `async run_index(reader, store, params, *, batch_size, include, exclude, only=None, dry_run=False, rebuild=False) -> IndexStats`

`reader` is any object exposing `async fetch_chats()` and `async fetch_messages(chat_id)`, so tests can substitute a fake for the asyncpg pool.

- [x] **Step 1: Add a fake reader to `tests/fakes.py`**

Append:

```python
class FakeReader:
    """Stand-in for the Postgres read layer used by the indexer."""

    def __init__(self, chats=None, messages_by_chat=None, fail_for=()):
        self._chats = chats or []
        self._messages = messages_by_chat or {}
        self._fail_for = set(fail_for)

    async def fetch_chats(self):
        return list(self._chats)

    async def fetch_messages(self, chat_id):
        if chat_id in self._fail_for:
            raise RuntimeError(f"boom for {chat_id}")
        return list(self._messages.get(chat_id, []))
```

- [x] **Step 2: Write the failing tests**

Create `tests/test_indexer.py`:

```python
from datetime import timedelta

from panorama_rag import indexer
from panorama_rag.chunking import ChunkParams
from tests.fakes import FakeReader, FakeStore, make_chat, make_index_message
from tests.test_chunking import DT

PARAMS = ChunkParams(target_tokens=384, overlap_tokens=76, hard_gap_seconds=21600)


def msgs(n, text="hello there friend"):
    return [
        make_index_message(message_id=i + 1, date=DT + timedelta(seconds=i * 60),
                           text=text)
        for i in range(n)
    ]


def setup(n=3, text="hello there friend", fail_for=()):
    chat = make_chat(id=-100)
    reader = FakeReader(chats=[chat], messages_by_chat={-100: msgs(n, text)},
                        fail_for=fail_for)
    return chat, reader, FakeStore()


async def test_first_run_upserts_everything():
    chat, reader, store = setup()
    stats = await indexer.run_index(reader, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set())
    assert stats.upserted == 1
    assert stats.skipped == 0
    assert stats.deleted == 0
    assert len(store.docs) == 1


async def test_second_run_embeds_nothing():
    chat, reader, store = setup()
    await indexer.run_index(reader, store, PARAMS, batch_size=100,
                            include=set(), exclude=set())
    store.calls.clear()
    stats = await indexer.run_index(reader, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set())
    assert stats.upserted == 0
    assert stats.skipped == 1
    assert store.calls == []  # zero embed calls


async def test_changed_text_is_re_embedded():
    chat, reader, store = setup(text="hello there friend")
    await indexer.run_index(reader, store, PARAMS, batch_size=100,
                            include=set(), exclude=set())
    _, reader2, _ = setup(text="completely different words now")
    stats = await indexer.run_index(reader2, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set())
    assert stats.upserted == 1


async def test_stale_chunks_are_deleted_after_upsert():
    chat, reader, store = setup()
    store.docs["-100:99:99"] = ("old", {"chat_id": -100, "content_hash": "stale"})
    stats = await indexer.run_index(reader, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set())
    assert stats.deleted == 1
    assert "-100:99:99" not in store.docs
    kinds = [kind for kind, _ in store.calls]
    assert kinds.index("add") < kinds.index("delete")


async def test_dry_run_makes_no_writes():
    chat, reader, store = setup()
    stats = await indexer.run_index(reader, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set(), dry_run=True)
    assert stats.chunks == 1
    assert store.calls == []
    assert store.docs == {}


async def test_rebuild_re_embeds_unchanged_chunks():
    chat, reader, store = setup()
    await indexer.run_index(reader, store, PARAMS, batch_size=100,
                            include=set(), exclude=set())
    stats = await indexer.run_index(reader, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set(), rebuild=True)
    assert stats.upserted == 1
    assert stats.skipped == 0


async def test_failing_chat_does_not_abort_the_run():
    good = make_chat(id=-100)
    bad = make_chat(id=-200, title="Bad")
    reader = FakeReader(chats=[bad, good],
                        messages_by_chat={-100: msgs(3), -200: msgs(3)},
                        fail_for={-200})
    store = FakeStore()
    stats = await indexer.run_index(reader, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set())
    assert stats.upserted == 1  # the good chat still indexed


async def test_only_filter_restricts_to_one_chat():
    a = make_chat(id=-100)
    b = make_chat(id=-200, title="Other")
    reader = FakeReader(chats=[a, b],
                        messages_by_chat={-100: msgs(3), -200: msgs(3)})
    store = FakeStore()
    stats = await indexer.run_index(reader, store, PARAMS, batch_size=100,
                                    include=set(), exclude=set(), only="-200")
    assert stats.chunks == 1
    assert all(md["chat_id"] == -200 for _t, md in store.docs.values())
```

- [x] **Step 3: Run the tests to verify they fail**

Run: `uv run pytest tests/test_indexer.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_rag.indexer'`

- [x] **Step 4: Implement the orchestrator**

Create `src/panorama_rag/indexer.py`:

```python
"""Orchestrates chunking, embedding, and Chroma storage, one chat at a time.

Idempotent and resumable by construction: chunk ids are deterministic and
content-hashed, so a crashed run is repaired by re-running it and only
unfinished work is paid for again. No checkpoints, no watermarks.
"""

import logging
from dataclasses import dataclass

from . import vectorstore
from .chunking import ChunkParams, chunk_chat

log = logging.getLogger("panorama_rag.indexer")


@dataclass(frozen=True)
class IndexStats:
    chunks: int = 0
    upserted: int = 0
    skipped: int = 0
    deleted: int = 0

    def __add__(self, other: "IndexStats") -> "IndexStats":
        return IndexStats(
            chunks=self.chunks + other.chunks,
            upserted=self.upserted + other.upserted,
            skipped=self.skipped + other.skipped,
            deleted=self.deleted + other.deleted,
        )


def chat_allowed(chat, include: set[str], exclude: set[str]) -> bool:
    """Same matching rules as ingest.dialog_allowed: chat id or @username."""
    keys = {str(chat.id)}
    if chat.username:
        keys.add("@" + chat.username)
        keys.add(chat.username)
    if include and keys.isdisjoint(include):
        return False
    if exclude and not keys.isdisjoint(exclude):
        return False
    return True


async def index_chat(reader, store, chat, params: ChunkParams, *, batch_size: int,
                     dry_run: bool = False, rebuild: bool = False,
                     on_sample=None) -> IndexStats:
    messages = await reader.fetch_messages(chat.id)
    chunks = chunk_chat(chat, messages, params)
    if not chunks:
        log.info("chat id=%s has no indexable messages", chat.id)
        return IndexStats()

    if on_sample:
        on_sample(chat, chunks)

    existing = {} if rebuild else vectorstore.existing_hashes(store, chat.id)
    to_upsert, stale = vectorstore.diff(chunks, existing)
    stats = IndexStats(chunks=len(chunks), upserted=len(to_upsert),
                       skipped=len(chunks) - len(to_upsert), deleted=len(stale))

    if dry_run:
        log.info("[dry-run] chat id=%s chunks=%s would-upsert=%s would-delete=%s",
                 chat.id, stats.chunks, stats.upserted, stats.deleted)
        return stats

    # Upsert before delete: a crash then leaves a stale chunk, never a hole.
    vectorstore.upsert_chunks(store, to_upsert, batch_size)
    vectorstore.delete_ids(store, stale, batch_size)
    log.info("indexed chat id=%s chunks=%s upserted=%s skipped=%s deleted=%s",
             chat.id, stats.chunks, stats.upserted, stats.skipped, stats.deleted)
    return stats


async def run_index(reader, store, params: ChunkParams, *, batch_size: int,
                    include: set[str], exclude: set[str], only: str | None = None,
                    dry_run: bool = False, rebuild: bool = False,
                    on_sample=None) -> IndexStats:
    if only:
        include = {only}
    chats = [c for c in await reader.fetch_chats()
             if chat_allowed(c, include, exclude)]
    total = IndexStats()
    for i, chat in enumerate(chats, start=1):
        try:
            total += await index_chat(
                reader, store, chat, params, batch_size=batch_size,
                dry_run=dry_run, rebuild=rebuild, on_sample=on_sample,
            )
        except Exception:  # one bad chat must not abort the whole run
            log.exception("indexing failed for chat id=%s, skipping", chat.id)
        if i % 25 == 0:
            log.info("progress %s/%s chats", i, len(chats))
    log.info("index complete: chunks=%s upserted=%s skipped=%s deleted=%s",
             total.chunks, total.upserted, total.skipped, total.deleted)
    return total
```

- [x] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_indexer.py -v`
Expected: PASS

- [x] **Step 6: Wire up the CLI**

In `src/panorama_rag/cli.py`, add to `build_parser()` after the `preview` parser:

```python
    p_index = sub.add_parser(
        "index", help="Chunk messages, embed them, and store them in Chroma Cloud"
    )
    p_index.add_argument("--chat", default=None, help="only this chat (id or @username)")
    p_index.add_argument("--dry-run", action="store_true",
                         help="print sample chunks and diff counts; no API calls")
    p_index.add_argument("--rebuild", action="store_true",
                         help="ignore stored hashes and re-embed from scratch")
    p_index.add_argument("--samples", type=int, default=2,
                         help="chunks to print per chat in --dry-run (default 2)")
```

Add the reader adapter and command alongside the existing `_DbAdapter`:

```python
class _ReadAdapter:
    """Binds the db module's index reads to a pooled connection."""

    def __init__(self, pool):
        self._pool = pool

    async def fetch_chats(self):
        async with self._pool.acquire() as conn:
            return await db_module.fetch_index_chats(conn)

    async def fetch_messages(self, chat_id):
        async with self._pool.acquire() as conn:
            return await db_module.fetch_index_messages(conn, chat_id)


def _make_sampler(n: int):
    def on_sample(chat, chunks):
        print(f"\n=== CHAT id={chat.id} title={chat.title!r} chunks={len(chunks)} ===")
        for c in chunks[:n]:
            print(f"\n--- {c.id} · {c.metadata['n_messages']} msgs · "
                  f"{c.metadata['senders']} ---")
            print(c.text)
    return on_sample


async def _cmd_index(args) -> None:
    settings = get_settings()
    pool = await _require_db(settings)
    try:
        params = ChunkParams(
            target_tokens=settings.chunk_target_tokens,
            overlap_tokens=settings.chunk_overlap_tokens,
            hard_gap_seconds=settings.chunk_hard_gap_seconds,
        )
        reader = _ReadAdapter(pool)
        store = None
        if not args.dry_run:
            store = build_store(settings, build_embeddings(settings))
            verify_collection(store, settings)
        await run_index(
            reader, store, params,
            batch_size=settings.chroma_upsert_batch,
            include=parse_filter(settings.include_chats),
            exclude=parse_filter(settings.exclude_chats),
            only=args.chat, dry_run=args.dry_run, rebuild=args.rebuild,
            on_sample=_make_sampler(args.samples) if args.dry_run else None,
        )
    finally:
        await pool.close()
```

Add the imports at the top of `cli.py`:

```python
from .chunking import ChunkParams
from .embedding import build_embeddings
from .indexer import run_index
from .vectorstore import build_store, verify_collection
```

And add to `main()`'s dispatch chain, before the `status` branch:

```python
    elif args.command == "index":
        asyncio.run(_cmd_index(args))
```

- [x] **Step 7: Verify the CLI wiring**

Run: `uv run panorama-rag index --help`
Expected: help text listing `--chat`, `--dry-run`, `--rebuild`, `--samples`.

Run: `uv run pytest tests/test_cli.py -v`
Expected: PASS (existing CLI tests unaffected).

- [x] **Step 8: Document in the README**

In the Usage code block, after the `preview` line, add:

```
uv run panorama-rag index --dry-run  # DRY RUN: print sample chunks, no embedding, no writes
uv run panorama-rag index            # chunk + embed + store in Chroma Cloud
uv run panorama-rag index --rebuild  # re-embed from scratch after changing chunk params
```

Add a section after **Security**:

```markdown
## Indexing (RAG step 2-3)

`index` reads the messages already in Postgres, packs them into ~384-token
conversation chunks, embeds them with OpenAI `text-embedding-3-large`, and
stores them in Chroma Cloud. Chunk ids are deterministic and content-hashed,
so re-running is cheap: unchanged chunks are never re-embedded. A first full
run over ~25K messages produces ~3,790 chunks for roughly $0.16.

**Privacy note: indexing sends the text of every ingested message to OpenAI's
embeddings API.** Ingestion alone keeps your corpus between Telegram and your
own Postgres; indexing does not. This is a deliberate trade for embedding
quality and zero infrastructure. To keep everything local instead, replace
`build_embeddings()` in `embedding.py` with a local model — it is the only
place the choice is made.

Run `index` after `sync` to keep the vector store current.
```

- [x] **Step 9: Run the full suite and commit**

Run: `uv run pytest -q`
Expected: all pass.

```bash
git add src/panorama_rag/indexer.py src/panorama_rag/cli.py tests/test_indexer.py tests/fakes.py README.md
git commit -m "feat: add index command wiring chunking, embeddings, and Chroma"
```

---

### Task 7: End-to-end verification against real services

**Files:** none created — this is a verification task producing evidence, not code.

**Interfaces:** consumes everything from Tasks 1-6.

**Prerequisite:** `.env` must contain a real `OPENAI_API_KEY`, `CHROMA_API_KEY`, `CHROMA_TENANT`, `CHROMA_DATABASE`, and the existing `DATABASE_URL`.

> **Status 2026-08-16:** Unblocked and complete. The Chroma Cloud tenant had no
> database, so `panorama_rag` was created under tenant
> `28614520-a8b1-463c-849f-40bc634b20a2` and both values were written to `.env`.
> All six steps have now run against the real services.
>
> **Step 4 caught a real bug.** The first re-run reported `upserted=2486
> skipped=1304` instead of `upserted=0 skipped=3790`. Cause: Chroma Cloud
> enforces a per-tenant quota of 300 records on `Get` and *silently truncates* an
> unbounded request to it, so `existing_hashes` saw only 300 of the largest
> chat's 2,786 chunks. Every run re-embedded the remaining 2,486, and stale ids
> beyond the first page could never be deleted. Fixed by paging `store.get` at
> `GET_PAGE_SIZE = 300`; `tests/fakes.py:FakeStore` now models the quota so the
> suite can catch this class of bug. Re-verified live: `upserted=0 skipped=3790`.

- [x] **Step 1: Dry run**

Run: `uv run panorama-rag index --dry-run --samples 2 2>&1 | head -60`
Expected: readable rendered chunks with a `Chat: … (…) · YYYY-MM-DD` header and `[MM-DD HH:MM] Name: text` lines, then a summary. Confirm no OpenAI or Chroma calls occurred (no network errors even with a bogus `CHROMA_API_KEY`).

- [x] **Step 2: Sanity-check the chunk count against the spec's prediction**

Run: `uv run panorama-rag index --dry-run 2>&1 | tail -3`
Expected: `chunks=3790` (the spec's measured figure). A wildly different number means a packing bug; investigate before embedding.

- [x] **Step 3: First real run**

Run: `uv run panorama-rag index`
Expected: completes; final log line reports `chunks=3790 upserted=3790 skipped=0 deleted=0`.

- [x] **Step 4: Verify idempotency — the key property**

Run: `uv run panorama-rag index`
Expected: `upserted=0 skipped=3790 deleted=0`. **Zero** embed calls on the second run.

- [x] **Step 5: Verify the model guard**

Run: `EMBEDDING_MODEL=text-embedding-3-small uv run panorama-rag index`
Expected: fails immediately with the "Vectors would be incompatible" RuntimeError, before any write.

- [ ] **Step 6: Commit any fixes**

If Steps 1-5 surfaced bugs, fix them, re-run the affected step, and commit:

```bash
git add -A
git commit -m "fix: <what the end-to-end run surfaced>"
```

---

## Self-Review

**Spec coverage.** Spec §4 architecture → Tasks 2/4/5/6. §5 chunking algorithm, eligibility, token counting, oversized messages → Task 2. §6 rendering, chunk id, content hash, metadata schema, collection guard → Tasks 2 and 5. §7 data flow, diff, batching, flags → Tasks 5 and 6. §8 configuration and the README privacy note → Tasks 1 and 6. §9 error handling → Task 6 (`run_index` per-chat handler) and Task 4 (`max_retries`). §10 testing → Tasks 2-6. §12 success criteria 1-8 → Task 7; criterion 9 → Task 6 Step 8; criterion 10 → Tasks 2-6.

**Known gaps, deliberately accepted.** Spec §9 lists bounded retry with backoff for Chroma Cloud network failures; `langchain_chroma` does not expose a retry hook, so this plan relies on the per-chat exception handler plus re-running (which is free for already-stored chunks). If real runs show flaky Chroma writes, add a retry wrapper around `store.add_documents` in `vectorstore.upsert_chunks`. Spec §7's `--chat` accepting a `@username` works through `chat_allowed`, which matches `tg_chats.username`.

**Type consistency.** `Chunk(id, text, content_hash, metadata)` is defined in Task 1 and used identically in Tasks 2, 5, 6. `IndexMessage` fields defined in Task 1 are produced by `db.fetch_index_messages` (Task 3), consumed by `chunking` (Task 2), and faked by `make_index_message` (Task 2). `ChunkParams(target_tokens, overlap_tokens, hard_gap_seconds)` is consistent across Tasks 2 and 6. `existing_hashes`/`diff`/`upsert_chunks`/`delete_ids` signatures in Task 5 match their call sites in Task 6. The `reader` protocol (`fetch_chats`, `fetch_messages`) is implemented by `_ReadAdapter` in Task 6 and `FakeReader` in Task 6 Step 1.
