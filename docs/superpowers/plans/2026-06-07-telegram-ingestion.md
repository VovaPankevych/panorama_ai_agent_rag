# Telegram Ingestion Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Python + Telethon CLI that logs into the user's own Telegram account and ingests text + metadata from all dialogs into Supabase Postgres, with resumable backfill and cheap incremental resync.

**Architecture:** A single CLI app with a pure transformation core (`transform.py`) flanked by two isolated I/O edges — Telegram (`telegram_client.py`) and Postgres (`db.py`) — wired together by an orchestrator (`ingest.py`). Idempotent upserts keyed on `(chat_id, message_id)` plus a `tg_sync_state` table make every run crash-safe and re-runnable.

**Tech Stack:** Python ≥3.10, Telethon (`>=1.36,<2`), asyncpg, pydantic-settings, pytest + pytest-asyncio, uv. Mirrors the conventions of the sibling `panorama_mcp` project.

**Spec:** `docs/superpowers/specs/2026-06-07-telegram-ingestion-design.md`

---

## Conventions & Deviations from Spec (read first)

These are deliberate, minor refinements made while planning. They are noted here so the implementer applies them consistently:

1. **Migrations live inside the package** at `src/panorama_rag/migrations/0001_init.sql` (not repo root), read via `importlib.resources`. Reason: robust path resolution whether run from source or installed. The file is still standalone SQL you can paste into the Supabase SQL editor.
2. **`tg_messages.sender_id` is a plain `BIGINT` (indexed), not a foreign key.** Reason: a message author entity isn't always resolvable during bulk iteration; a hard FK would risk referential failures. `tg_messages.chat_id` keeps its FK (chats are always upserted first). The RAG layer can still `LEFT JOIN tg_senders`.
3. **Link-preview-only messages stay text** (`media_type = NULL`); `web_preview` is intentionally excluded from media detection so ordinary messages containing a URL aren't mislabeled as media.
4. **DB tests run against a Postgres given by `TEST_DATABASE_URL`** and skip cleanly if it's unset (instead of the `pytest-postgresql` plugin named illustratively in the spec). Reason: works natively with asyncpg, no local PG binaries or Docker plugin quirks. A one-line Docker command is documented for spinning one up.

Everything else follows the spec exactly.

---

## File Structure

```
panorama_rag/
  pyproject.toml                      # uv-managed, hatchling, mirrors panorama_mcp
  .env.example                        # documented config template
  .gitignore                          # append secrets/session/log patterns
  README.md                           # setup + usage + security notes
  src/panorama_rag/
    __init__.py                       # version string
    __main__.py                       # entrypoint -> cli.main()
    cli.py                            # argparse subcommands: login/backfill/sync/status
    config.py                         # pydantic-settings Settings + get_settings()
    models.py                         # Chat / Sender / Message dataclasses
    transform.py                      # PURE: Telethon objects -> model rows
    telegram_client.py               # Telethon wrapper: build/login/iter + FloodWait
    db.py                             # asyncpg pool, schema apply, upserts, sync_state
    ingest.py                         # orchestrator: backfill + incremental sync
    migrations/
      __init__.py
      0001_init.sql                   # idempotent DDL (4 tables + indexes)
  tests/
    __init__.py
    fakes.py                          # FakeMessage/Entity/Dialog/Client/Db doubles
    test_config.py
    test_models.py
    test_transform.py
    test_ingest_resume.py
    test_db_upsert.py                 # skipped unless TEST_DATABASE_URL is set
    test_cli.py
```

Responsibilities are split by job: `transform.py` is the only place message-mapping logic lives (pure, no I/O, exhaustively unit-tested); the two I/O edges are quarantined in `telegram_client.py` and `db.py`; `ingest.py` holds the control flow and is tested with fakes.

---

## Task 1: Project scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `src/panorama_rag/__init__.py`
- Create: `tests/__init__.py`
- Modify: `.gitignore`
- Create: `.env.example`

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[project]
name = "panorama-rag"
version = "0.1.0"
description = "Telegram ingestion layer for panorama_rag — pulls chat history into Supabase Postgres"
requires-python = ">=3.10"
dependencies = [
    "telethon>=1.36,<2",
    "asyncpg>=0.29",
    "pydantic>=2",
    "pydantic-settings>=2",
]

[project.scripts]
panorama-rag = "panorama_rag.__main__:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/panorama_rag"]

[dependency-groups]
dev = ["pytest>=8", "pytest-asyncio>=0.23"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

- [ ] **Step 2: Create package and test `__init__.py` files**

`src/panorama_rag/__init__.py`:
```python
__version__ = "0.1.0"
```

`tests/__init__.py`:
```python
```
(empty file)

- [ ] **Step 3: Append secret patterns to `.gitignore`**

The file currently contains only `/.idea`. Append:
```gitignore
# Secrets & local state
.env
*.session
*.session-journal

# Logs
*.log
```

- [ ] **Step 4: Write `.env.example`**

```dotenv
# Telegram app credentials from https://my.telegram.org (API development tools)
TG_API_ID=123456
TG_API_HASH=your_api_hash_here

# Telethon StringSession — leave empty, fill in with the value printed by `panorama-rag login`
TG_SESSION=

# Supabase direct Postgres connection (NOT the REST URL). Use the "Direct connection"
# or "Session pooler" URI from Supabase > Project Settings > Database.
DATABASE_URL=postgresql://postgres:password@db.xxxx.supabase.co:5432/postgres?sslmode=require

# Optional dialog filter (comma-separated chat ids or @usernames). Empty = all dialogs.
INCLUDE_CHATS=
EXCLUDE_CHATS=

# Optional tuning
BATCH_SIZE=500
INTER_BATCH_DELAY=0.0
FLOOD_SLEEP_THRESHOLD=60
```

- [ ] **Step 5: Install dependencies**

Run: `uv sync`
Expected: resolves and installs telethon, asyncpg, pydantic-settings, pytest, pytest-asyncio; creates `.venv` and `uv.lock`.

- [ ] **Step 6: Verify the package imports**

Run: `uv run python -c "import panorama_rag; print(panorama_rag.__version__)"`
Expected: prints `0.1.0`

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml uv.lock src/panorama_rag/__init__.py tests/__init__.py .gitignore .env.example
git commit -m "chore: scaffold panorama_rag telegram ingestion package"
```

---

## Task 2: Configuration (`config.py`)

**Files:**
- Create: `src/panorama_rag/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing test**

`tests/test_config.py`:
```python
from panorama_rag.config import Settings, parse_filter


def test_settings_reads_env(monkeypatch):
    monkeypatch.setenv("TG_API_ID", "555")
    monkeypatch.setenv("TG_API_HASH", "abc123")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/db")
    monkeypatch.setenv("BATCH_SIZE", "250")

    s = Settings(_env_file=None)

    assert s.tg_api_id == 555
    assert s.tg_api_hash == "abc123"
    assert s.database_url == "postgresql://u:p@h:5432/db"
    assert s.batch_size == 250
    assert s.flood_sleep_threshold == 60  # default


def test_settings_optional_fields_default_none(monkeypatch):
    monkeypatch.delenv("TG_API_ID", raising=False)
    monkeypatch.delenv("TG_SESSION", raising=False)
    s = Settings(_env_file=None)
    assert s.tg_api_id is None
    assert s.tg_session is None
    assert s.include_chats is None


def test_parse_filter_splits_and_strips():
    assert parse_filter("123, @foo ,456") == {"123", "@foo", "456"}
    assert parse_filter("") == set()
    assert parse_filter(None) == set()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_rag.config'`

- [ ] **Step 3: Write minimal implementation**

`src/panorama_rag/config.py`:
```python
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # Telegram
    tg_api_id: int | None = None
    tg_api_hash: str | None = None
    tg_session: str | None = None

    # Database
    database_url: str | None = None

    # Dialog filtering (comma-separated chat ids or @usernames)
    include_chats: str | None = None
    exclude_chats: str | None = None

    # Tuning
    batch_size: int = 500
    inter_batch_delay: float = 0.0
    flood_sleep_threshold: int = 60


def parse_filter(value: str | None) -> set[str]:
    if not value:
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_config.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add src/panorama_rag/config.py tests/test_config.py
git commit -m "feat: add settings config with env loading and dialog filter parsing"
```

---

## Task 3: Domain models (`models.py`)

**Files:**
- Create: `src/panorama_rag/models.py`
- Test: `tests/test_models.py`

- [ ] **Step 1: Write the failing test**

`tests/test_models.py`:
```python
from datetime import datetime, timezone

from panorama_rag.models import Chat, Message, Sender


def test_models_construct_and_are_frozen():
    chat = Chat(id=-100123, type="channel", title="News", username="news", members_count=42)
    sender = Sender(id=7, username="bob", first_name="Bob", last_name=None, is_bot=False)
    msg = Message(
        chat_id=-100123,
        message_id=10,
        sender_id=7,
        date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        edit_date=None,
        text="hi",
        reply_to_message_id=None,
        forward_origin=None,
        media_type=None,
        media_file_id=None,
        is_service=False,
    )
    assert chat.username == "news"
    assert sender.first_name == "Bob"
    assert msg.text == "hi"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_models.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_rag.models'`

- [ ] **Step 3: Write minimal implementation**

`src/panorama_rag/models.py`:
```python
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Chat:
    id: int
    type: str  # "user" | "group" | "supergroup" | "channel"
    title: str | None
    username: str | None
    members_count: int | None


@dataclass(frozen=True)
class Sender:
    id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    is_bot: bool


@dataclass(frozen=True)
class Message:
    chat_id: int
    message_id: int
    sender_id: int | None
    date: datetime
    edit_date: datetime | None
    text: str
    reply_to_message_id: int | None
    forward_origin: str | None
    media_type: str | None
    media_file_id: str | None
    is_service: bool
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_models.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add src/panorama_rag/models.py tests/test_models.py
git commit -m "feat: add Chat/Sender/Message domain models"
```

---

## Task 4: Transformation core (`transform.py`)

This is the highest-value test surface. All functions are pure: they read documented Telethon attributes and return model rows. Tests use lightweight `SimpleNamespace`-based fakes (defined in `tests/fakes.py`) that mimic those attributes.

**Files:**
- Create: `tests/fakes.py`
- Create: `src/panorama_rag/transform.py`
- Test: `tests/test_transform.py`

- [ ] **Step 1: Add message/entity/dialog fakes to `tests/fakes.py`**

`tests/fakes.py`:
```python
from types import SimpleNamespace


def make_message(**overrides):
    """A stand-in for telethon.tl.custom.message.Message.

    Defaults represent a plain text message with no media, reply, or forward.
    Media helper properties default to None so transform's media detection works.
    """
    base = dict(
        id=1,
        chat_id=-100,
        sender_id=7,
        date=None,
        edit_date=None,
        message="hello",
        reply_to_msg_id=None,
        fwd_from=None,
        action=None,
        sender=None,
        # media helper properties
        photo=None,
        document=None,
        voice=None,
        video=None,
        video_note=None,
        audio=None,
        gif=None,
        sticker=None,
        contact=None,
        geo=None,
        poll=None,
        web_preview=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def make_user(**overrides):
    base = dict(id=7, username="bob", first_name="Bob", last_name=None, bot=False)
    base.update(overrides)
    return SimpleNamespace(**base)


def make_dialog(**overrides):
    base = dict(
        id=-100,
        name="My Group",
        is_user=False,
        is_group=True,
        is_channel=False,
        entity=SimpleNamespace(username="mygroup", participants_count=12),
    )
    base.update(overrides)
    return SimpleNamespace(**base)
```

- [ ] **Step 2: Write failing tests for text, service, reply, forward**

`tests/test_transform.py`:
```python
from datetime import datetime, timezone

from panorama_rag import transform
from tests.fakes import make_dialog, make_message, make_user


def test_plain_text_message():
    dt = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    msg = make_message(id=10, chat_id=-100, sender_id=7, message="hi there", date=dt)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.chat_id == -100
    assert row.message_id == 10
    assert row.sender_id == 7
    assert row.text == "hi there"
    assert row.date == dt
    assert row.is_service is False
    assert row.media_type is None
    assert row.media_file_id is None


def test_empty_text_becomes_empty_string():
    msg = make_message(message=None)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.text == ""


def test_service_message_detected():
    msg = make_message(message=None, action=object())
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.is_service is True


def test_reply_reference_captured():
    msg = make_message(reply_to_msg_id=99)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.reply_to_message_id == 99


def test_forward_origin_from_username():
    fwd = make_user(username="origin_chan", first_name=None)
    msg = make_message(fwd_from=object(), sender=None)
    # forward origin is derived from the precomputed string the orchestrator passes,
    # but transform also accepts a fwd_from with a resolvable name; see helper test below.
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.forward_origin == "<forwarded>"
```

> Note: forwards in MTProto carry a `fwd_from` header whose origin may be a hidden name, a user, or a channel. We keep v1 simple: if `fwd_from` is present we record the marker string `"<forwarded>"`. Richer origin extraction is a future enhancement (it requires resolving peers and is noisy). The test above locks this behavior.

- [ ] **Step 3: Write failing tests for media detection**

Append to `tests/test_transform.py`:
```python
from types import SimpleNamespace


def test_media_type_photo():
    msg = make_message(message="", photo=SimpleNamespace(id=555))
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type == "photo"
    assert row.media_file_id == "555"


def test_media_type_voice_prefers_voice_over_document():
    doc = SimpleNamespace(id=888)
    msg = make_message(message="", voice=doc, document=doc)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type == "voice"
    assert row.media_file_id == "888"


def test_media_type_document_fallback():
    msg = make_message(message="report", document=SimpleNamespace(id=777))
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type == "document"
    assert row.media_file_id == "777"
    assert row.text == "report"  # caption preserved


def test_web_preview_is_not_media():
    msg = make_message(message="look https://x.com", web_preview=SimpleNamespace(id=1))
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type is None
    assert row.media_file_id is None
```

- [ ] **Step 4: Write failing tests for sender and chat mapping**

Append to `tests/test_transform.py`:
```python
def test_sender_to_row():
    user = make_user(id=7, username="bob", first_name="Bob", last_name="X", bot=False)
    row = transform.sender_to_row(user, sender_id=7)
    assert row.id == 7
    assert row.username == "bob"
    assert row.first_name == "Bob"
    assert row.last_name == "X"
    assert row.is_bot is False


def test_sender_to_row_none_entity_returns_none():
    assert transform.sender_to_row(None, sender_id=7) is None


def test_chat_to_row_group():
    dialog = make_dialog(id=-100, name="My Group", is_group=True, is_channel=False, is_user=False)
    row = transform.chat_to_row(dialog)
    assert row.id == -100
    assert row.type == "group"
    assert row.title == "My Group"
    assert row.username == "mygroup"
    assert row.members_count == 12


def test_chat_to_row_user_type():
    dialog = make_dialog(
        id=7, name="Bob", is_user=True, is_group=False, is_channel=False,
        entity=SimpleNamespace(username="bob"),
    )
    row = transform.chat_to_row(dialog)
    assert row.type == "user"
    assert row.members_count is None
```

- [ ] **Step 5: Run tests to verify they fail**

Run: `uv run pytest tests/test_transform.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'panorama_rag.transform'`

- [ ] **Step 6: Write minimal implementation**

`src/panorama_rag/transform.py`:
```python
"""Pure mapping from Telethon objects to domain model rows. No I/O."""

from .models import Chat, Message, Sender

# Ordered so specialized document subtypes win over the generic "document".
# web_preview is intentionally excluded: a link preview does not make a text
# message into "media".
_MEDIA_CHECKS = (
    ("photo", "photo"),
    ("voice", "voice"),
    ("video_note", "video_note"),
    ("video", "video"),
    ("audio", "audio"),
    ("gif", "gif"),
    ("sticker", "sticker"),
    ("document", "document"),
    ("contact", "contact"),
    ("geo", "geo"),
    ("poll", "poll"),
)


def _media_type(msg) -> str | None:
    for attr, label in _MEDIA_CHECKS:
        if getattr(msg, attr, None) is not None:
            return label
    return None


def _media_file_id(msg) -> str | None:
    photo = getattr(msg, "photo", None)
    if photo is not None and getattr(photo, "id", None) is not None:
        return str(photo.id)
    document = getattr(msg, "document", None)
    if document is not None and getattr(document, "id", None) is not None:
        return str(document.id)
    return None


def _forward_origin(msg) -> str | None:
    return "<forwarded>" if getattr(msg, "fwd_from", None) is not None else None


def _dialog_type(dialog) -> str:
    if getattr(dialog, "is_user", False):
        return "user"
    if getattr(dialog, "is_channel", False):
        # Telethon flags megagroups as both group and channel; treat broadcast
        # channels as "channel", supergroups as "supergroup".
        return "supergroup" if getattr(dialog, "is_group", False) else "channel"
    return "group"


def message_to_row(msg, chat_id: int) -> Message:
    return Message(
        chat_id=chat_id,
        message_id=msg.id,
        sender_id=getattr(msg, "sender_id", None),
        date=msg.date,
        edit_date=getattr(msg, "edit_date", None),
        text=getattr(msg, "message", None) or "",
        reply_to_message_id=getattr(msg, "reply_to_msg_id", None),
        forward_origin=_forward_origin(msg),
        media_type=_media_type(msg),
        media_file_id=_media_file_id(msg),
        is_service=getattr(msg, "action", None) is not None,
    )


def sender_to_row(entity, sender_id: int | None) -> Sender | None:
    if entity is None or sender_id is None:
        return None
    return Sender(
        id=sender_id,
        username=getattr(entity, "username", None),
        first_name=getattr(entity, "first_name", None),
        last_name=getattr(entity, "last_name", None),
        is_bot=bool(getattr(entity, "bot", False)),
    )


def chat_to_row(dialog) -> Chat:
    entity = getattr(dialog, "entity", None)
    return Chat(
        id=dialog.id,
        type=_dialog_type(dialog),
        title=getattr(dialog, "name", None),
        username=getattr(entity, "username", None),
        members_count=getattr(entity, "participants_count", None),
    )
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `uv run pytest tests/test_transform.py -v`
Expected: PASS (all transform tests pass)

- [ ] **Step 8: Commit**

```bash
git add src/panorama_rag/transform.py tests/test_transform.py tests/fakes.py
git commit -m "feat: add pure transform layer mapping Telethon objects to rows"
```

---

## Task 5: Database layer (`db.py` + schema)

`db.py` owns the Postgres edge: applying the schema, batched idempotent upserts, and `sync_state` reads/writes. Tests run against a real Postgres pointed to by `TEST_DATABASE_URL` and skip if it's unset.

**Files:**
- Create: `src/panorama_rag/migrations/__init__.py`
- Create: `src/panorama_rag/migrations/0001_init.sql`
- Create: `src/panorama_rag/db.py`
- Test: `tests/test_db_upsert.py`

- [ ] **Step 1: Write the schema SQL**

`src/panorama_rag/migrations/__init__.py`:
```python
```
(empty file — makes the migrations directory an importable package for `importlib.resources`)

`src/panorama_rag/migrations/0001_init.sql`:
```sql
CREATE TABLE IF NOT EXISTS tg_chats (
    id             BIGINT PRIMARY KEY,
    type           TEXT NOT NULL,
    title          TEXT,
    username       TEXT,
    members_count  INTEGER,
    first_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_synced_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS tg_senders (
    id            BIGINT PRIMARY KEY,
    username      TEXT,
    first_name    TEXT,
    last_name     TEXT,
    is_bot        BOOLEAN NOT NULL DEFAULT false,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tg_messages (
    chat_id             BIGINT NOT NULL REFERENCES tg_chats(id),
    message_id          BIGINT NOT NULL,
    sender_id           BIGINT,
    date                TIMESTAMPTZ NOT NULL,
    edit_date           TIMESTAMPTZ,
    text                TEXT NOT NULL DEFAULT '',
    reply_to_message_id BIGINT,
    forward_origin      TEXT,
    media_type          TEXT,
    media_file_id       TEXT,
    is_service          BOOLEAN NOT NULL DEFAULT false,
    ingested_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_tg_messages_chat_date ON tg_messages (chat_id, date);
CREATE INDEX IF NOT EXISTS idx_tg_messages_sender ON tg_messages (sender_id);

CREATE TABLE IF NOT EXISTS tg_sync_state (
    chat_id           BIGINT PRIMARY KEY REFERENCES tg_chats(id),
    newest_message_id BIGINT,
    oldest_message_id BIGINT,
    backfill_complete BOOLEAN NOT NULL DEFAULT false,
    last_synced_at    TIMESTAMPTZ
);
```

- [ ] **Step 2: Write the failing test**

`tests/test_db_upsert.py`:
```python
import os
from datetime import datetime, timezone

import pytest

from panorama_rag import db
from panorama_rag.models import Chat, Message, Sender

TEST_DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DSN, reason="set TEST_DATABASE_URL to run database tests"
)


@pytest.fixture
async def pool():
    p = await db.connect(TEST_DSN)
    async with p.acquire() as conn:
        # Clean slate for a deterministic test run.
        await conn.execute(
            "DROP TABLE IF EXISTS tg_sync_state, tg_messages, tg_senders, tg_chats CASCADE"
        )
        await db.apply_schema(conn)
    yield p
    await p.close()


def _msg(message_id, text="hi", edit_date=None):
    return Message(
        chat_id=-100, message_id=message_id, sender_id=7,
        date=datetime(2026, 1, 1, tzinfo=timezone.utc), edit_date=edit_date,
        text=text, reply_to_message_id=None, forward_origin=None,
        media_type=None, media_file_id=None, is_service=False,
    )


async def test_upsert_messages_is_idempotent(pool):
    async with pool.acquire() as conn:
        await db.upsert_chats(conn, [Chat(-100, "group", "G", None, None)])
        await db.upsert_messages(conn, [_msg(1), _msg(2)])
        await db.upsert_messages(conn, [_msg(1), _msg(2)])  # second time: no dupes
        count = await conn.fetchval("SELECT count(*) FROM tg_messages")
    assert count == 2


async def test_upsert_message_updates_edit(pool):
    edited = datetime(2026, 2, 2, tzinfo=timezone.utc)
    async with pool.acquire() as conn:
        await db.upsert_chats(conn, [Chat(-100, "group", "G", None, None)])
        await db.upsert_messages(conn, [_msg(1, text="original")])
        await db.upsert_messages(conn, [_msg(1, text="edited", edit_date=edited)])
        row = await conn.fetchrow("SELECT text, edit_date FROM tg_messages WHERE message_id=1")
    assert row["text"] == "edited"
    assert row["edit_date"] == edited


async def test_sync_state_merges_monotonically(pool):
    async with pool.acquire() as conn:
        await db.upsert_chats(conn, [Chat(-100, "group", "G", None, None)])
        await db.update_sync_state(conn, -100, newest=50, oldest=10, backfill_complete=False)
        await db.update_sync_state(conn, -100, newest=40, oldest=5, backfill_complete=True)
        state = await db.get_sync_state(conn, -100)
    assert state.newest_message_id == 50   # GREATEST kept the higher newest
    assert state.oldest_message_id == 5    # LEAST kept the lower oldest
    assert state.backfill_complete is True


async def test_upsert_senders_is_idempotent(pool):
    async with pool.acquire() as conn:
        await db.upsert_senders(conn, [Sender(7, "bob", "Bob", None, False)])
        await db.upsert_senders(conn, [Sender(7, "bob2", "Bob", None, False)])
        row = await conn.fetchrow("SELECT username FROM tg_senders WHERE id=7")
    assert row["username"] == "bob2"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/test_db_upsert.py -v`
Expected (no `TEST_DATABASE_URL`): SKIPPED. To actually exercise it, start a throwaway Postgres and set the env var:
```bash
docker run --rm -d --name pg-test -e POSTGRES_PASSWORD=postgres -p 55432:5432 postgres:16
export TEST_DATABASE_URL="postgresql://postgres:postgres@localhost:55432/postgres"
uv run pytest tests/test_db_upsert.py -v
```
Expected with the DB up: FAIL — `module 'panorama_rag.db' has no attribute 'connect'`

- [ ] **Step 4: Write minimal implementation**

`src/panorama_rag/db.py`:
```python
"""Postgres edge: schema application, batched idempotent upserts, sync state."""

from dataclasses import dataclass
from importlib import resources

import asyncpg

from .models import Chat, Message, Sender


@dataclass(frozen=True)
class SyncState:
    chat_id: int
    newest_message_id: int | None
    oldest_message_id: int | None
    backfill_complete: bool


async def connect(dsn: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(dsn, min_size=1, max_size=4)


def _schema_sql() -> str:
    return resources.files("panorama_rag.migrations").joinpath("0001_init.sql").read_text()


async def apply_schema(conn: asyncpg.Connection) -> None:
    await conn.execute(_schema_sql())


async def upsert_chats(conn: asyncpg.Connection, chats: list[Chat]) -> None:
    if not chats:
        return
    await conn.executemany(
        """
        INSERT INTO tg_chats (id, type, title, username, members_count, last_synced_at)
        VALUES ($1, $2, $3, $4, $5, now())
        ON CONFLICT (id) DO UPDATE SET
            type = EXCLUDED.type,
            title = EXCLUDED.title,
            username = EXCLUDED.username,
            members_count = EXCLUDED.members_count,
            last_synced_at = now()
        """,
        [(c.id, c.type, c.title, c.username, c.members_count) for c in chats],
    )


async def upsert_senders(conn: asyncpg.Connection, senders: list[Sender]) -> None:
    if not senders:
        return
    await conn.executemany(
        """
        INSERT INTO tg_senders (id, username, first_name, last_name, is_bot)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (id) DO UPDATE SET
            username = EXCLUDED.username,
            first_name = EXCLUDED.first_name,
            last_name = EXCLUDED.last_name,
            is_bot = EXCLUDED.is_bot
        """,
        [(s.id, s.username, s.first_name, s.last_name, s.is_bot) for s in senders],
    )


async def upsert_messages(conn: asyncpg.Connection, messages: list[Message]) -> None:
    if not messages:
        return
    await conn.executemany(
        """
        INSERT INTO tg_messages (
            chat_id, message_id, sender_id, date, edit_date, text,
            reply_to_message_id, forward_origin, media_type, media_file_id, is_service
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        ON CONFLICT (chat_id, message_id) DO UPDATE SET
            text = EXCLUDED.text,
            edit_date = EXCLUDED.edit_date,
            media_type = EXCLUDED.media_type,
            media_file_id = EXCLUDED.media_file_id
        """,
        [
            (
                m.chat_id, m.message_id, m.sender_id, m.date, m.edit_date, m.text,
                m.reply_to_message_id, m.forward_origin, m.media_type,
                m.media_file_id, m.is_service,
            )
            for m in messages
        ],
    )


async def update_sync_state(
    conn: asyncpg.Connection,
    chat_id: int,
    newest: int | None,
    oldest: int | None,
    backfill_complete: bool,
) -> None:
    await conn.execute(
        """
        INSERT INTO tg_sync_state (chat_id, newest_message_id, oldest_message_id,
                                   backfill_complete, last_synced_at)
        VALUES ($1, $2, $3, $4, now())
        ON CONFLICT (chat_id) DO UPDATE SET
            newest_message_id = GREATEST(tg_sync_state.newest_message_id, EXCLUDED.newest_message_id),
            oldest_message_id = LEAST(tg_sync_state.oldest_message_id, EXCLUDED.oldest_message_id),
            backfill_complete = tg_sync_state.backfill_complete OR EXCLUDED.backfill_complete,
            last_synced_at = now()
        """,
        chat_id, newest, oldest, backfill_complete,
    )


async def get_sync_state(conn: asyncpg.Connection, chat_id: int) -> SyncState | None:
    row = await conn.fetchrow(
        "SELECT chat_id, newest_message_id, oldest_message_id, backfill_complete "
        "FROM tg_sync_state WHERE chat_id = $1",
        chat_id,
    )
    if row is None:
        return None
    return SyncState(
        chat_id=row["chat_id"],
        newest_message_id=row["newest_message_id"],
        oldest_message_id=row["oldest_message_id"],
        backfill_complete=row["backfill_complete"],
    )
```

> Note on `GREATEST`/`LEAST`: Postgres ignores `NULL` arguments, so merging against a fresh row (where stored values are `NULL`) correctly keeps the incoming value.

- [ ] **Step 5: Run test to verify it passes**

Run (with the Docker Postgres from Step 3 still running and `TEST_DATABASE_URL` exported):
`uv run pytest tests/test_db_upsert.py -v`
Expected: PASS (4 passed)

Then stop the throwaway DB: `docker stop pg-test`

- [ ] **Step 6: Commit**

```bash
git add src/panorama_rag/db.py src/panorama_rag/migrations/ tests/test_db_upsert.py
git commit -m "feat: add Postgres schema and idempotent upsert/sync-state layer"
```

---

## Task 6: Ingestion orchestrator (`ingest.py`)

Holds the control flow for backfill and incremental sync. Pure resume helpers are unit-tested directly; the loops are tested with `FakeClient`/`FakeDb` doubles.

**Files:**
- Modify: `tests/fakes.py` (add `FakeClient`, `FakeDb`)
- Create: `src/panorama_rag/ingest.py`
- Test: `tests/test_ingest_resume.py`

- [ ] **Step 1: Add `FakeClient` and `FakeDb` to `tests/fakes.py`**

Append to `tests/fakes.py`:
```python
class FakeClient:
    """Mimics the subset of telegram_client used by ingest.

    `messages_by_chat` maps chat_id -> list of fake messages ordered NEWEST first
    (matching Telethon's default iteration order).
    """

    def __init__(self, dialogs=None, messages_by_chat=None):
        self._dialogs = dialogs or []
        self._messages = messages_by_chat or {}
        self.iter_calls = []  # records (chat_id, offset_id, min_id)

    async def iter_dialogs(self):
        for d in self._dialogs:
            yield d

    async def iter_messages(self, chat_id, offset_id=0, min_id=0):
        self.iter_calls.append((chat_id, offset_id, min_id))
        for m in self._messages.get(chat_id, []):
            if offset_id and m.id >= offset_id:
                continue  # older-than-offset only (newest->oldest paging)
            if min_id and m.id <= min_id:
                continue  # strictly newer than min_id
            yield m

    def entity_for(self, chat_id):
        return chat_id  # ingest passes this straight back into iter_messages


class FakeDb:
    """In-memory stand-in for the db module's functions."""

    def __init__(self):
        self.chats = {}
        self.senders = {}
        self.messages = {}  # (chat_id, message_id) -> Message
        self.sync_state = {}  # chat_id -> SyncState-like

    async def upsert_chats(self, chats):
        for c in chats:
            self.chats[c.id] = c

    async def upsert_senders(self, senders):
        for s in senders:
            self.senders[s.id] = s

    async def upsert_messages(self, messages):
        for m in messages:
            self.messages[(m.chat_id, m.message_id)] = m

    async def get_sync_state(self, chat_id):
        return self.sync_state.get(chat_id)

    async def update_sync_state(self, chat_id, newest, oldest, backfill_complete):
        from panorama_rag.db import SyncState

        prev = self.sync_state.get(chat_id)
        prev_newest = prev.newest_message_id if prev else None
        prev_oldest = prev.oldest_message_id if prev else None
        prev_done = prev.backfill_complete if prev else False
        self.sync_state[chat_id] = SyncState(
            chat_id=chat_id,
            newest_message_id=max([x for x in (prev_newest, newest) if x is not None], default=None),
            oldest_message_id=min([x for x in (prev_oldest, oldest) if x is not None], default=None),
            backfill_complete=prev_done or backfill_complete,
        )
```

- [ ] **Step 2: Write failing tests for resume helpers**

`tests/test_ingest_resume.py`:
```python
from panorama_rag import ingest
from panorama_rag.db import SyncState


def test_backfill_offset_id_none_state_is_zero():
    assert ingest.backfill_offset_id(None) == 0


def test_backfill_offset_id_resumes_from_oldest():
    state = SyncState(chat_id=-100, newest_message_id=50, oldest_message_id=10, backfill_complete=False)
    assert ingest.backfill_offset_id(state) == 10


def test_sync_min_id_none_state_is_zero():
    assert ingest.sync_min_id(None) == 0


def test_sync_min_id_uses_newest():
    state = SyncState(chat_id=-100, newest_message_id=50, oldest_message_id=10, backfill_complete=False)
    assert ingest.sync_min_id(state) == 50
```

- [ ] **Step 3: Write failing tests for the backfill and sync loops**

Append to `tests/test_ingest_resume.py`:
```python
from tests.fakes import FakeClient, FakeDb, make_dialog, make_message


def _dialog(chat_id):
    return make_dialog(id=chat_id, name=f"chat{chat_id}", is_group=True, is_channel=False, is_user=False)


async def test_backfill_ingests_all_and_marks_complete():
    msgs = [make_message(id=i, chat_id=-100, sender_id=7, message=f"m{i}") for i in (3, 2, 1)]
    client = FakeClient(dialogs=[_dialog(-100)], messages_by_chat={-100: msgs})
    db = FakeDb()

    await ingest.run_backfill(client, db, batch_size=2)

    assert len(db.messages) == 3
    assert db.sync_state[-100].backfill_complete is True
    assert db.sync_state[-100].newest_message_id == 3
    assert db.sync_state[-100].oldest_message_id == 1


async def test_backfill_skips_already_complete_chats():
    client = FakeClient(dialogs=[_dialog(-100)], messages_by_chat={-100: [make_message(id=1)]})
    db = FakeDb()
    db.sync_state[-100] = SyncState(-100, newest_message_id=1, oldest_message_id=1, backfill_complete=True)

    await ingest.run_backfill(client, db, batch_size=10)

    assert client.iter_calls == []  # no message iteration happened for a completed chat


async def test_sync_fetches_only_newer_messages():
    # Stored newest is 2; only message id 3 is newer and should be ingested.
    all_msgs = [make_message(id=i, chat_id=-100, message=f"m{i}") for i in (3, 2, 1)]
    client = FakeClient(dialogs=[_dialog(-100)], messages_by_chat={-100: all_msgs})
    db = FakeDb()
    db.chats[-100] = None
    db.sync_state[-100] = SyncState(-100, newest_message_id=2, oldest_message_id=1, backfill_complete=True)

    await ingest.run_sync(client, db, batch_size=10)

    assert set(k[1] for k in db.messages) == {3}
    assert db.sync_state[-100].newest_message_id == 3


async def test_failing_chat_does_not_abort_run():
    class Boom(FakeClient):
        async def iter_messages(self, chat_id, offset_id=0, min_id=0):
            if chat_id == -100:
                raise RuntimeError("restricted channel")
            for m in self._messages.get(chat_id, []):
                yield m

    client = Boom(
        dialogs=[_dialog(-100), _dialog(-200)],
        messages_by_chat={-200: [make_message(id=9, chat_id=-200)]},
    )
    db = FakeDb()

    await ingest.run_backfill(client, db, batch_size=10)  # must not raise

    assert (-200, 9) in db.messages  # the healthy chat still got ingested


def test_filter_includes_only_listed_chats():
    assert ingest.dialog_allowed(_dialog(-100), include={"-100"}, exclude=set()) is True
    assert ingest.dialog_allowed(_dialog(-200), include={"-100"}, exclude=set()) is False


def test_filter_excludes_listed_chats():
    assert ingest.dialog_allowed(_dialog(-100), include=set(), exclude={"-100"}) is False


def test_filter_matches_username():
    # _dialog uses make_dialog's default entity (username="mygroup")
    assert ingest.dialog_allowed(_dialog(-100), include={"@mygroup"}, exclude=set()) is True
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `uv run pytest tests/test_ingest_resume.py -v`
Expected: FAIL — `module 'panorama_rag.ingest' has no attribute 'backfill_offset_id'`

- [ ] **Step 5: Write minimal implementation**

`src/panorama_rag/ingest.py`:
```python
"""Orchestrates backfill and incremental sync between Telegram and Postgres."""

import logging

from . import transform

log = logging.getLogger("panorama_rag.ingest")


def backfill_offset_id(state) -> int:
    """Backfill pages newest->oldest; resume from the lowest id we already stored."""
    if state and state.oldest_message_id:
        return state.oldest_message_id
    return 0


def sync_min_id(state) -> int:
    """Incremental sync wants only messages newer than the newest we stored."""
    if state and state.newest_message_id:
        return state.newest_message_id
    return 0


def dialog_allowed(dialog, include: set[str], exclude: set[str]) -> bool:
    """Honor the include/exclude filter. Keys match by chat id or @username."""
    keys = {str(dialog.id)}
    username = getattr(getattr(dialog, "entity", None), "username", None)
    if username:
        keys.add("@" + username)
        keys.add(username)
    if include and keys.isdisjoint(include):
        return False
    if exclude and not keys.isdisjoint(exclude):
        return False
    return True


async def _discover_chats(client, db, include: set[str], exclude: set[str]):
    chats = []
    dialogs = []
    async for dialog in client.iter_dialogs():
        if not dialog_allowed(dialog, include, exclude):
            continue
        chats.append(transform.chat_to_row(dialog))
        dialogs.append(dialog)
    await db.upsert_chats(chats)
    return dialogs


async def _ingest_chat(client, db, chat_id, entity, *, offset_id, min_id, batch_size):
    """Iterate a single chat, upserting in batches. Returns (count, newest, oldest)."""
    batch: list = []
    senders: dict = {}
    count = 0
    newest = None
    oldest = None

    async def flush(backfill_complete):
        nonlocal batch, senders
        if batch:
            await db.upsert_senders(list(senders.values()))
            await db.upsert_messages(batch)
            await db.update_sync_state(
                chat_id, newest=newest, oldest=oldest, backfill_complete=backfill_complete
            )
            batch = []
            senders = {}

    async for msg in client.iter_messages(entity, offset_id=offset_id, min_id=min_id):
        row = transform.message_to_row(msg, chat_id)
        batch.append(row)
        count += 1
        newest = row.message_id if newest is None else max(newest, row.message_id)
        oldest = row.message_id if oldest is None else min(oldest, row.message_id)

        sender_entity = getattr(msg, "sender", None)
        sender_row = transform.sender_to_row(sender_entity, row.sender_id)
        if sender_row is not None:
            senders[sender_row.id] = sender_row

        if len(batch) >= batch_size:
            await flush(backfill_complete=False)

    await flush(backfill_complete=False)
    return count, newest, oldest


async def run_backfill(client, db, *, batch_size: int = 500,
                       include: set[str] = frozenset(), exclude: set[str] = frozenset()) -> None:
    dialogs = await _discover_chats(client, db, include, exclude)
    for i, dialog in enumerate(dialogs, start=1):
        chat_id = dialog.id
        state = await db.get_sync_state(chat_id)
        if state and state.backfill_complete:
            log.info("skip backfilled chat %s/%s id=%s", i, len(dialogs), chat_id)
            continue
        entity = client.entity_for(chat_id)
        try:
            count, newest, oldest = await _ingest_chat(
                client, db, chat_id, entity,
                offset_id=backfill_offset_id(state), min_id=0, batch_size=batch_size,
            )
            await db.update_sync_state(
                chat_id, newest=newest, oldest=oldest, backfill_complete=True
            )
            log.info("backfilled chat %s/%s id=%s msgs=%s", i, len(dialogs), chat_id, count)
        except Exception:  # one bad chat must not abort the whole run
            log.exception("backfill failed for chat id=%s, skipping", chat_id)


async def run_sync(client, db, *, batch_size: int = 500,
                   include: set[str] = frozenset(), exclude: set[str] = frozenset()) -> None:
    dialogs = await _discover_chats(client, db, include, exclude)
    for i, dialog in enumerate(dialogs, start=1):
        chat_id = dialog.id
        state = await db.get_sync_state(chat_id)
        entity = client.entity_for(chat_id)
        try:
            count, newest, oldest = await _ingest_chat(
                client, db, chat_id, entity,
                offset_id=0, min_id=sync_min_id(state), batch_size=batch_size,
            )
            log.info("synced chat %s/%s id=%s new=%s", i, len(dialogs), chat_id, count)
        except Exception:
            log.exception("sync failed for chat id=%s, skipping", chat_id)
```

> Note: `update_sync_state` is called both per-batch (so an interrupted run persists partial progress with `backfill_complete=False`) and once at the end with `backfill_complete=True`. The DB layer's `GREATEST`/`LEAST` merge keeps the bounds monotonic across those calls.

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_ingest_resume.py -v`
Expected: PASS (11 passed)

- [ ] **Step 7: Commit**

```bash
git add src/panorama_rag/ingest.py tests/test_ingest_resume.py tests/fakes.py
git commit -m "feat: add ingest orchestrator with resumable backfill and incremental sync"
```

---

## Task 7: Telegram client wrapper (`telegram_client.py`)

Wraps Telethon: builds the client from settings, runs interactive login, and exposes `iter_dialogs`/`iter_messages`/`entity_for` with FloodWait handling — matching the interface `ingest.py` already consumes (verified by `FakeClient`).

**Files:**
- Create: `src/panorama_rag/telegram_client.py`
- Test: `tests/test_telegram_client.py`

- [ ] **Step 1: Write the failing test (FloodWait retry is the only unit-testable logic)**

`tests/test_telegram_client.py`:
```python
import pytest
from telethon.errors import FloodWaitError

from panorama_rag.telegram_client import sleep_for_flood


class _Recorder:
    def __init__(self):
        self.slept = []

    async def __call__(self, seconds):
        self.slept.append(seconds)


async def test_sleep_for_flood_sleeps_requested_seconds():
    rec = _Recorder()
    err = FloodWaitError(request=None)
    err.seconds = 7
    await sleep_for_flood(err, sleeper=rec)
    assert rec.slept == [7]
```

> Note: live login, `iter_dialogs`, and `iter_messages` against real Telegram are covered by the manual integration smoke test in Task 9 (they need a real account and can't be unit-tested meaningfully). We unit-test the one piece of pure logic — the flood-wait sleep.

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_telegram_client.py -v`
Expected: FAIL — `cannot import name 'sleep_for_flood'`

- [ ] **Step 3: Write minimal implementation**

`src/panorama_rag/telegram_client.py`:
```python
"""Telethon edge: build client, interactive login, dialog/message iteration."""

import asyncio
import logging

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

from .config import Settings

log = logging.getLogger("panorama_rag.telegram")


async def sleep_for_flood(err: FloodWaitError, sleeper=asyncio.sleep) -> None:
    log.warning("FloodWait: sleeping %s seconds", err.seconds)
    await sleeper(err.seconds)


def build_client(settings: Settings) -> TelegramClient:
    if not settings.tg_api_id or not settings.tg_api_hash:
        raise RuntimeError("TG_API_ID and TG_API_HASH are required (see .env.example)")
    return TelegramClient(
        StringSession(settings.tg_session or None),
        settings.tg_api_id,
        settings.tg_api_hash,
        flood_sleep_threshold=settings.flood_sleep_threshold,
    )


async def login(settings: Settings) -> str:
    """Interactive login. Returns a StringSession to save into TG_SESSION."""
    client = build_client(settings)
    await client.start()  # prompts for phone, code, and 2FA password as needed
    session_str = client.session.save()
    await client.disconnect()
    return session_str


class TelegramSource:
    """Adapts a connected TelegramClient to the interface ingest.py expects."""

    def __init__(self, client: TelegramClient):
        self._client = client

    async def iter_dialogs(self):
        async for dialog in self._client.iter_dialogs():
            yield dialog

    async def iter_messages(self, entity, offset_id=0, min_id=0):
        while True:
            try:
                async for msg in self._client.iter_messages(
                    entity, offset_id=offset_id, min_id=min_id
                ):
                    yield msg
                return
            except FloodWaitError as err:
                await sleep_for_flood(err)
                # loop retries the iteration after sleeping

    def entity_for(self, dialog_id):
        return dialog_id
```

> Note: Telethon's `flood_sleep_threshold` already auto-sleeps short flood waits internally; `sleep_for_flood` plus the retry loop handle waits longer than that threshold so the run survives them instead of crashing.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_telegram_client.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add src/panorama_rag/telegram_client.py tests/test_telegram_client.py
git commit -m "feat: add Telethon client wrapper with login and FloodWait handling"
```

---

## Task 8: CLI (`cli.py` + `__main__.py`)

Wires the four subcommands. Each command builds settings, constructs the real client/db, and calls into `ingest`. The argument parser is unit-tested; command bodies are thin glue exercised by the manual smoke test.

**Files:**
- Create: `src/panorama_rag/cli.py`
- Create: `src/panorama_rag/__main__.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write the failing test**

`tests/test_cli.py`:
```python
import pytest

from panorama_rag.cli import build_parser


def test_parser_has_all_commands():
    parser = build_parser()
    for cmd in ("login", "backfill", "sync", "status"):
        args = parser.parse_args([cmd])
        assert args.command == cmd


def test_parser_requires_a_command():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli.py -v`
Expected: FAIL — `cannot import name 'build_parser'`

- [ ] **Step 3: Write minimal implementation**

`src/panorama_rag/cli.py`:
```python
"""Command-line interface: login / backfill / sync / status."""

import argparse
import asyncio
import logging

from . import db as db_module
from .config import get_settings, parse_filter
from .ingest import run_backfill, run_sync
from .telegram_client import TelegramSource, build_client, login


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="panorama-rag", description="Telegram ingestion layer")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="Interactive login; prints a session string for TG_SESSION")
    sub.add_parser("backfill", help="Backfill full history for all dialogs")
    sub.add_parser("sync", help="Incrementally ingest new messages since last run")
    sub.add_parser("status", help="Print per-chat message counts and sync state")
    return parser


async def _cmd_login() -> None:
    settings = get_settings()
    session_str = await login(settings)
    print("\nLogin successful. Add this line to your .env:\n")
    print(f"TG_SESSION={session_str}\n")


async def _require_db(settings):
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required (see .env.example)")
    pool = await db_module.connect(settings.database_url)
    async with pool.acquire() as conn:
        await db_module.apply_schema(conn)
    return pool


class _DbAdapter:
    """Binds the db module's functions to a pooled connection for ingest.py."""

    def __init__(self, pool):
        self._pool = pool

    async def _run(self, fn, *args):
        async with self._pool.acquire() as conn:
            return await fn(conn, *args)

    async def upsert_chats(self, chats):
        await self._run(db_module.upsert_chats, chats)

    async def upsert_senders(self, senders):
        await self._run(db_module.upsert_senders, senders)

    async def upsert_messages(self, messages):
        await self._run(db_module.upsert_messages, messages)

    async def get_sync_state(self, chat_id):
        return await self._run(db_module.get_sync_state, chat_id)

    async def update_sync_state(self, chat_id, newest, oldest, backfill_complete):
        async with self._pool.acquire() as conn:
            await db_module.update_sync_state(conn, chat_id, newest, oldest, backfill_complete)


async def _cmd_ingest(kind: str) -> None:
    settings = get_settings()
    pool = await _require_db(settings)
    client = build_client(settings)
    await client.start()
    try:
        source = TelegramSource(client)
        adapter = _DbAdapter(pool)
        include = parse_filter(settings.include_chats)
        exclude = parse_filter(settings.exclude_chats)
        runner = run_backfill if kind == "backfill" else run_sync
        await runner(
            source, adapter, batch_size=settings.batch_size,
            include=include, exclude=exclude,
        )
    finally:
        await client.disconnect()
        await pool.close()


async def _cmd_status() -> None:
    settings = get_settings()
    pool = await _require_db(settings)
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT c.id, c.title,
                       count(m.message_id) AS msgs,
                       s.backfill_complete
                FROM tg_chats c
                LEFT JOIN tg_messages m ON m.chat_id = c.id
                LEFT JOIN tg_sync_state s ON s.chat_id = c.id
                GROUP BY c.id, c.title, s.backfill_complete
                ORDER BY msgs DESC
                """
            )
        for r in rows:
            done = "done" if r["backfill_complete"] else "pending"
            print(f"{r['id']:>16}  {r['msgs']:>8}  [{done}]  {r['title'] or ''}")
    finally:
        await pool.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = build_parser().parse_args()
    if args.command == "login":
        asyncio.run(_cmd_login())
    elif args.command in ("backfill", "sync"):
        asyncio.run(_cmd_ingest(args.command))
    elif args.command == "status":
        asyncio.run(_cmd_status())


if __name__ == "__main__":
    main()
```

`src/panorama_rag/__main__.py`:
```python
from .cli import main

if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_cli.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Verify the CLI is wired end-to-end (help output)**

Run: `uv run panorama-rag --help`
Expected: usage text listing the `login`, `backfill`, `sync`, `status` subcommands.

- [ ] **Step 6: Commit**

```bash
git add src/panorama_rag/cli.py src/panorama_rag/__main__.py tests/test_cli.py
git commit -m "feat: add CLI with login/backfill/sync/status commands"
```

---

## Task 9: README and manual smoke test

**Files:**
- Create: `README.md`

- [ ] **Step 1: Write `README.md`**

```markdown
# panorama_rag — Telegram ingestion layer

Logs into your own Telegram account via MTProto (Telethon) and ingests text +
metadata from all your dialogs into Supabase Postgres. Resumable backfill plus
cheap incremental resync. This is sub-project 1 of a RAG system; indexing/search
is a separate later project that reads these tables.

## Setup

1. Create a Telegram app at https://my.telegram.org → API development tools → get
   `api_id` and `api_hash`.
2. Create a Supabase project; copy the **Direct connection** (or Session pooler)
   Postgres URI from Project Settings → Database.
3. `cp .env.example .env` and fill in `TG_API_ID`, `TG_API_HASH`, `DATABASE_URL`.
4. `uv sync`

## Usage

```bash
uv run panorama-rag login      # interactive: phone + code (+ 2FA). Prints TG_SESSION.
# paste the printed TG_SESSION=... line into .env

uv run panorama-rag backfill   # one-time: pull full history of every dialog
uv run panorama-rag sync       # repeatable: pull only new messages (cron this)
uv run panorama-rag status     # per-chat message counts and backfill state
```

Run `sync` on a schedule, e.g. crontab:
```
0 * * * * cd /path/to/panorama_rag && /path/to/uv run panorama-rag sync >> sync.log 2>&1
```

## Security

- **`TG_SESSION` grants full access to your Telegram account.** Treat it like a
  password. It lives only in `.env` (gitignored). Revoke anytime in Telegram →
  Settings → Devices.
- `DATABASE_URL` contains your DB password — same treatment.
- Only run this against an account you own or are explicitly authorized to access.

## Development

```bash
uv run pytest -v                # unit tests (DB tests skip without TEST_DATABASE_URL)

# To run the DB idempotency tests against a throwaway Postgres:
docker run --rm -d --name pg-test -e POSTGRES_PASSWORD=postgres -p 55432:5432 postgres:16
export TEST_DATABASE_URL="postgresql://postgres:postgres@localhost:55432/postgres"
uv run pytest tests/test_db_upsert.py -v
docker stop pg-test
```

## Scope

Captures text + metadata only; media is recorded as a type label + file id
reference (no binaries downloaded). Edits are captured opportunistically;
deletions are not tracked. See `docs/superpowers/specs/2026-06-07-telegram-ingestion-design.md`.
```

- [ ] **Step 2: Manual integration smoke test (requires a real account + Supabase)**

This is a human-run checklist, not an automated test:
```bash
uv run panorama-rag login                 # complete phone/code/2FA, paste TG_SESSION into .env
uv run panorama-rag backfill              # watch progress logs; let it finish (or Ctrl-C midway)
uv run panorama-rag status                # confirm chats show message counts and [done]
uv run panorama-rag backfill              # re-run: completed chats are skipped, no duplicates
uv run panorama-rag sync                  # confirm it reports few/zero new messages
```
Verify in Supabase: `SELECT count(*) FROM tg_messages;` is non-zero and stable across a repeated `sync`.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: add README with setup, usage, and security notes"
```

---

## Task 10: Final verification

- [ ] **Step 1: Run the full unit test suite**

Run: `uv run pytest -v`
Expected: all tests pass; `tests/test_db_upsert.py` shows SKIPPED (unless `TEST_DATABASE_URL` is set).

- [ ] **Step 2: Confirm the package builds**

Run: `uv build`
Expected: builds an sdist and wheel into `dist/` without error (confirms `migrations/0001_init.sql` is packaged under `panorama_rag`).

- [ ] **Step 3: Confirm no secrets are tracked**

Run: `git status --porcelain && git ls-files | grep -E "\.env$|\.session$" || echo "clean: no secrets tracked"`
Expected: `clean: no secrets tracked`

- [ ] **Step 4: Final commit (if anything outstanding)**

```bash
git add -A
git commit -m "chore: finalize telegram ingestion layer" || echo "nothing to commit"
```

---

## Self-Review

**1. Spec coverage** — every spec section maps to a task:

| Spec requirement | Task(s) |
|---|---|
| Python + Telethon, mirrors panorama_mcp conventions | 1 |
| `config.py` via pydantic-settings + `.env` | 2 |
| Domain models | 3 |
| Text+metadata extraction; media as placeholder+file_id; reply/forward/service | 4 |
| Normalized chat ids / composite PK / 4-table schema / indexes | 4 (ids), 5 (schema) |
| Idempotent upserts; `sync_state` tracks both ends | 5 |
| Backfill (page backward) + incremental (`min_id`) | 6 |
| Per-chat isolation; crash-safe resume | 6 (isolation/resume), 5 (idempotency) |
| Login/2FA, session persistence, FloodWait handling | 7 |
| CLI: login/backfill/sync/status | 8 |
| Rate-limit politeness (`flood_sleep_threshold`, inter-batch delay config) | 2 (config), 7 (flood) |
| All-dialogs breadth + include/exclude filter | 2 (`parse_filter`), 6 (`dialog_allowed` + discovery filtering), 8 (CLI wiring) |
| Security posture (.gitignore, .env.example, redaction, README) | 1, 9 |
| Testing strategy (transform pure tests, resume tests, db idempotency) | 4, 6, 5 |
| Success criteria (idempotent re-run, skip errors, no secrets) | 6, 5, 10 |

**Gap found during review, now integrated:** the include/exclude filter was initially parsed (Task 2) but never applied. It is now wired end-to-end directly in the tasks: `dialog_allowed` + filtered `_discover_chats` and the `include`/`exclude` parameters on `run_backfill`/`run_sync` live in Task 6 (with `test_filter_*` unit tests), and Task 8's `_cmd_ingest` builds the sets via `parse_filter` and passes them in. No separate addendum or open gap remains.

**2. Placeholder scan** — no TBD/TODO/"handle edge cases" placeholders; every code step contains complete code.

**3. Type consistency** — `SyncState` (fields `newest_message_id`, `oldest_message_id`, `backfill_complete`) is used identically in `db.py`, `FakeDb`, and tests. `Message`/`Chat`/`Sender` field names match across `models.py`, `transform.py`, `db.py` upserts, and tests. The ingest interface (`iter_dialogs`, `iter_messages(entity, offset_id, min_id)`, `entity_for`, `upsert_*`, `get_sync_state`, `update_sync_state`) matches between `FakeClient`/`FakeDb`, `TelegramSource`/`_DbAdapter`, and `ingest.py`.

---

## Execution Handoff

(Filled in by the writing-plans skill after the plan is saved.)
