# Telegram Ingestion Layer — Design Spec

- **Date:** 2026-06-07
- **Project:** `panorama_rag`
- **Status:** Approved (design phase) — ready for implementation planning
- **Scope:** Sub-project 1 of a future RAG system. This spec covers **only** the Telegram access + ingestion layer.

---

## 1. Goal

Build a Python CLI application that logs into the user's own Telegram account via MTProto and ingests **text + metadata** from **all dialogs** (private chats, groups, channels) into **Supabase Postgres**. Ingestion is **resumable and incremental**: a full backfill of history, then cheap repeated syncs of only new messages. The resulting Postgres tables are a clean, reusable data source that a later RAG spec will index (embeddings / `pgvector`).

### In scope
- Interactive login to a Telegram **user account** (phone code + 2FA), with persisted session.
- Discovery of all dialogs, with an optional include/exclude filter (default: everything).
- Backfill of complete message history per chat.
- Incremental resync of new messages per chat.
- Writing normalized rows directly into Supabase Postgres via batched, idempotent upserts.

### Out of scope (this spec)
- RAG indexing, embeddings, vector search, Q&A — **separate later spec**.
- Downloading media binaries; transcription/OCR. (Media is stored as a placeholder + `file_id` reference only.)
- Always-on / real-time live sync daemon.
- Message edit history and deletion tracking (see Non-Goals).
- Any UI. This is a CLI run manually or via cron.

---

## 2. Context

`panorama_rag` is a fresh, empty project in the **Panorama / GoPadel** ecosystem. Siblings establish the stack:
- `panorama_mcp` — **Python** (`uv`, `pyproject.toml`, `config.py` + `.env`, deployed on Vercel).
- Booking apps — TypeScript/React/Vite.

No existing Supabase/Postgres usage was found in siblings, so the schema here is greenfield. We mirror `panorama_mcp`'s `config.py` + `.env` (pydantic-settings) conventions.

---

## 3. Locked Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Scope | Ingestion layer only | Step 1 of RAG; keeps spec focused and yields a reusable data source |
| Stack | **Python + Telethon** | Matches `panorama_mcp`; most mature MTProto user-client library; Python-first RAG ecosystem |
| Protocol | Use Telethon (don't hand-roll MTProto) | Implementing raw MTProto is huge and error-prone |
| Content | Text + metadata only | Exactly what RAG needs; media kept as `[placeholder]` + `file_id` for later enrichment |
| Sync model | Backfill, then incremental resync | Complete history + cheap repeatable updates, no daemon |
| Storage | **Supabase managed Postgres**, direct connection | Natural home for `pgvector` later; direct connection (asyncpg) avoids the slow/rate-limited REST API for bulk writes |
| Breadth | All dialogs, optional include/exclude filter | User asked for "all"; filter defaults to everything |
| Pipeline | Direct streaming (Telethon → transform → upsert) | Fewest moving parts; idempotent; cron-friendly |

---

## 4. Architecture

A single Python CLI app built on Telethon. Run manually or via cron. No always-on process, no UI.

### Modules (each one job, independently testable)

| Module | Responsibility | Depends on |
|---|---|---|
| `config.py` | Load & validate settings from `.env` (pydantic-settings) | — |
| `telegram_client.py` | Wrap Telethon: login/2FA, session persistence, `iter_dialogs`, `iter_messages` paging, FloodWait handling | config |
| `models.py` | Normalized row types: `Chat`, `Sender`, `Message` | — |
| `transform.py` | **Pure functions**: Telethon objects → normalized rows; media → `[placeholder]` + `file_id`; reply/forward refs | models |
| `db.py` | asyncpg pool, apply migration, batched `ON CONFLICT` upserts, read/write `sync_state` | config, models |
| `ingest.py` | Orchestrator: per chat → resume point → page messages → batch → upsert → update state → log progress | all above |
| `cli.py` / `__main__.py` | Commands: `login`, `backfill`, `sync`, `status` | ingest |

**Key boundary:** `transform.py` is pure (no I/O), so the trickiest logic — mapping Telegram's object zoo to clean rows — is fully unit-testable without network or DB. `telegram_client.py` and `db.py` isolate the two I/O edges behind small interfaces; `ingest.py` orchestrates.

### Project structure
```
panorama_rag/
  pyproject.toml          # uv-managed, mirrors panorama_mcp
  .env.example  .gitignore  README.md
  migrations/0001_init.sql
  src/panorama_rag/
    __init__.py  __main__.py  cli.py
    config.py  telegram_client.py
    models.py  transform.py  db.py  ingest.py
  tests/
    test_transform.py  test_ingest_resume.py  test_db_upsert.py
```

---

## 5. Database Schema

Four tables in Supabase Postgres.

### `tg_chats` — one row per dialog
| Column | Type | Notes |
|---|---|---|
| `id` | BIGINT PK | **Normalized** marked peer id (`telethon.utils.get_peer_id`) |
| `type` | TEXT NOT NULL | `user` \| `group` \| `supergroup` \| `channel` |
| `title` | TEXT | Title or full name |
| `username` | TEXT NULL | `@handle` |
| `members_count` | INT NULL | Optional |
| `first_seen_at` | TIMESTAMPTZ DEFAULT now() | |
| `last_synced_at` | TIMESTAMPTZ | |

### `tg_senders` — one row per author (normalized, not duplicated per message)
| Column | Type | Notes |
|---|---|---|
| `id` | BIGINT PK | Telegram user id |
| `username` | TEXT NULL | |
| `first_name` | TEXT NULL | |
| `last_name` | TEXT NULL | |
| `is_bot` | BOOLEAN DEFAULT false | |
| `first_seen_at` | TIMESTAMPTZ DEFAULT now() | |

### `tg_messages` — core table
| Column | Type | Notes |
|---|---|---|
| `chat_id` | BIGINT NOT NULL | FK → `tg_chats(id)` |
| `message_id` | BIGINT NOT NULL | Telegram per-chat message id |
| `sender_id` | BIGINT NULL | FK → `tg_senders(id)`; null for some service/anon messages |
| `date` | TIMESTAMPTZ NOT NULL | Message date |
| `edit_date` | TIMESTAMPTZ NULL | |
| `text` | TEXT | Message text or media caption; `''` if none |
| `reply_to_message_id` | BIGINT NULL | |
| `forward_origin` | TEXT NULL | Short description of forward source |
| `media_type` | TEXT NULL | `photo`/`document`/`voice`/`video`/`sticker`/`webpage`/…; NULL if pure text |
| `media_file_id` | TEXT NULL | Reference for later media enrichment |
| `is_service` | BOOLEAN DEFAULT false | Service/system messages (joins, pins, …), kept and flagged |
| `ingested_at` | TIMESTAMPTZ DEFAULT now() | |
| | | **PRIMARY KEY (`chat_id`, `message_id`)** |

Indexes: `(chat_id, date)` for chronological reads; `(sender_id)` for sender lookups. (FTS / `pgvector` added later by the RAG spec.)

### `tg_sync_state` — resume bookkeeping
| Column | Type | Notes |
|---|---|---|
| `chat_id` | BIGINT PK | FK → `tg_chats(id)` |
| `newest_message_id` | BIGINT | Max ingested id → drives incremental `min_id` |
| `oldest_message_id` | BIGINT | Min ingested id → backfill resume (paging backward) |
| `backfill_complete` | BOOLEAN DEFAULT false | |
| `last_synced_at` | TIMESTAMPTZ | |

### Schema design decisions
1. **Composite PK `(chat_id, message_id)`** — Telegram message ids are unique only *within* a chat. Makes upserts idempotent; re-runs never duplicate.
2. **Normalized chat ids** — Telethon represents peers inconsistently (users positive, channels `-100…`). Store the canonical marked id so ids stay stable across runs and into the RAG layer.
3. **`sync_state` tracks both ends** — `newest_message_id` drives cheap incremental pulls; `oldest_message_id` + `backfill_complete` let an interrupted backfill resume paging backward instead of restarting.
4. **Upsert policy** — messages: `ON CONFLICT (chat_id, message_id) DO UPDATE` on `text`/`edit_date` (captures edits if a message is re-seen); chats/senders: `DO UPDATE` on mutable profile fields; `sync_state`: `DO UPDATE`.
5. **Service messages** kept with `is_service=true` so the RAG layer can filter them rather than losing data.
6. **No `raw JSONB` column in v1** — lean text+metadata; can be added later non-destructively if needed.

### Migration management
A single idempotent `migrations/0001_init.sql` (using `CREATE TABLE IF NOT EXISTS`) applied by `db.py` on startup. (Supabase CLI migrations are an acceptable alternative; the self-contained SQL file keeps the app standalone.)

---

## 6. Data Flow

### CLI commands
- **`login`** *(one-time, interactive)* — sends the code to the phone, prompts for it, handles 2FA password, then persists the session (StringSession).
- **`backfill`** — discover all dialogs → upsert into `tg_chats` (apply filter); then per chat, page messages **backward** (`offset_id`) in batches until history is exhausted; set `backfill_complete=true`.
- **`sync`** *(incremental — the cron target)* — per chat, fetch only messages newer than `newest_message_id` (`min_id`), upsert, advance state.
- **`status`** — print per-chat message counts and sync state.

### Rate-limit politeness
- Telethon's `flood_sleep_threshold` auto-sleeps short `FloodWait`s; longer `FloodWaitError`s are caught and slept for the exact requested seconds, then resumed.
- Sequential per-chat processing with a small configurable inter-batch delay. Telethon fetches ~100 messages/request; rows are flushed to Postgres in configurable batches (default 500).

---

## 7. Error Handling & Resumability

Built to be crash-safe and re-runnable:
- **Idempotent upserts** — kill any time and re-run; `sync_state` resumes exactly where it stopped.
- **Per-chat isolation** — one chat erroring (e.g., a restricted channel) logs a warning and is skipped; the run continues and records partial progress.
- **Network drops** — Telethon auto-reconnects; **transient DB errors** — retry with backoff.
- **Graceful Ctrl-C** — finish and flush the current batch, persist state, exit cleanly.
- **Structured progress logging** — e.g. `chat 12/240 · 3,418 msgs ingested · paging backward…`.

---

## 8. Configuration & Security

### Configuration — `pydantic-settings` reading `.env` (mirrors `panorama_mcp`), with committed `.env.example`
| Var | Purpose |
|---|---|
| `TG_API_ID`, `TG_API_HASH` | App credentials from my.telegram.org |
| `TG_SESSION` | Telethon `StringSession`, written after `login` |
| `DATABASE_URL` | Supabase **direct** connection URI (`sslmode=require`) |
| `INCLUDE_CHATS` / `EXCLUDE_CHATS` *(optional)* | Filter dialogs; default = all |
| `BATCH_SIZE`, `INTER_BATCH_DELAY` *(optional)* | Tuning knobs with sane defaults |

### Security posture — two highly sensitive secrets
- The **Telegram session string grants full access to the account** — the crown jewel. Stored only in `.env` (gitignored) or a `chmod 600` file; never logged, never committed. README documents revocation (Telegram → Settings → Devices) and rotation.
- `DATABASE_URL` carries the DB password — same treatment.
- `.gitignore` covers `.env`, `*.session`, and logs. Secrets are redacted from log output.
- **Legitimacy:** accesses the user's *own* account using the user's *own* credentials via interactive login — the exact mechanism official Telegram clients use. README states plainly it must only be run against an account the user owns or is explicitly authorized to access.

---

## 9. Testing Strategy

TDD — tests first.
- **`transform.py`** (highest value): pure-function unit tests feeding Telegram-shaped fixture objects and asserting exact output rows (text, media `[placeholder]`+`file_id`, reply/forward refs, service flag, normalized ids). No network, no DB.
- **Resume logic**: with a mocked client + fake db, assert the correct `min_id`/`offset_id` is chosen from `sync_state` and that state transitions correctly.
- **`db.py` idempotency**: against an ephemeral Postgres (`pytest-postgresql`), insert twice → no duplicates; re-fetch an edited message → updated; `sync_state` advances.
- **Manual integration smoke test** against a real account, behind an env flag.

---

## 10. Non-Goals & Future Enhancements

Deferred (noted so the boundary is explicit):
- **Message edits** — captured only opportunistically when a message is re-fetched; no dedicated edit-history scan.
- **Message deletions** — not tracked (Telegram doesn't expose deletions in history APIs).
- **Media binaries / transcription / OCR** — only `media_type` + `media_file_id` stored; enrichment is a later spec.
- **Real-time live sync daemon** — current model is backfill + cron'd incremental.
- **RAG indexing (embeddings, `pgvector`, retrieval, Q&A)** — the next sub-project that consumes these tables.

---

## 11. Success Criteria

1. `login` authenticates a real account (incl. 2FA) and persists a reusable session.
2. `backfill` populates `tg_chats`, `tg_senders`, `tg_messages` for all (filtered) dialogs, with `backfill_complete=true` per chat on completion.
3. Interrupting and re-running `backfill` resumes without duplicating rows.
4. `sync` ingests only new messages on subsequent runs (verified by row counts and `newest_message_id` advancing).
5. Upserts are idempotent: running `sync` with no new messages changes nothing.
6. Restricted/erroring chats are skipped without aborting the run.
7. No secrets appear in logs or git.
8. Unit tests for `transform.py` and resume logic pass; `db.py` idempotency test passes against ephemeral Postgres.
