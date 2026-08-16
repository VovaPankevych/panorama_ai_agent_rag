# panorama_rag — Telegram ingestion layer

Logs into your own Telegram account via MTProto (Telethon) and ingests text +
metadata from all your dialogs into Supabase Postgres. Resumable backfill plus
cheap incremental resync. This is sub-project 1 of a RAG system; indexing/search
is a separate later project that reads these tables.

## Setup

1. Create a Telegram app at https://my.telegram.org → API development tools → get
   `api_id` and `api_hash`. (The `api_id` identifies the *app*, not the account —
   it does not have to belong to the account whose history you read.)
2. Create a Supabase project; copy the **Direct connection** (or Session pooler)
   Postgres URI from Project Settings → Database.
3. `cp .env.example .env` and fill in `TG_API_ID`, `TG_API_HASH`, `DATABASE_URL`.
4. `make install` (wraps `uv sync`)

## Usage

Every command is in the `Makefile`. Run `make` on its own to list them:

```bash
make login         # interactive: phone + code (+ 2FA). Prints TG_SESSION.
make qr-login      # alternative: scan a QR from the official app — no code needed.
                   # Telegram app -> Settings -> Devices -> Link Desktop Device.
# paste the printed TG_SESSION=... line into .env

make preview       # DRY RUN: print a small sample of fetched data, no DB writes (try first)
make backfill      # one-time: pull full history of every dialog
make sync          # repeatable: pull only new messages into Postgres
make status        # per-chat message counts and backfill state

make index-dry     # DRY RUN: print sample chunks, no embedding, no writes
make index         # chunk + embed + store in Chroma Cloud
make index-rebuild # re-embed from scratch after changing chunk params

make refresh       # sync + index: bring Postgres AND Chroma up to date (cron this)
```

Extra flags go through `ARGS`, like `npm run x -- --flag`:

```bash
make index ARGS="--chat @somechat"
make test ARGS="tests/test_chunking.py -v"
```

Each target is a thin wrapper over `uv run panorama-rag <command>`, so the CLI is
still there if you prefer it: `uv run panorama-rag sync`.

Run `refresh` on a schedule, e.g. crontab (absolute paths — cron has a bare PATH):

```
0 * * * * cd /path/to/panorama_rag && /usr/bin/make refresh >> refresh.log 2>&1
```

## Security

- **`TG_SESSION` grants full access to your Telegram account.** Treat it like a
  password. It lives only in `.env` (gitignored). Revoke anytime in Telegram →
  Settings → Devices.
- `DATABASE_URL` contains your DB password — same treatment.
- Only run this against an account you own or are explicitly authorized to access.

## Indexing (RAG steps 2-3)

`index` reads the messages already in Postgres, packs them into ~384-token
conversation chunks, embeds them with OpenAI `text-embedding-3-large`, and stores
them in Chroma Cloud. Chunk ids are deterministic and content-hashed, so
re-running is cheap: unchanged chunks are never re-embedded. A first full run
over ~25K messages produces ~3,790 chunks for roughly $0.16; the second run
embeds nothing.

Chunks are built by **gap-bounded token packing** — messages are packed in time
order up to the token target, with a hard break when the chat has been silent for
more than 6 hours. This keeps a question and the reply that answered it in the
same chunk, which per-message chunking cannot do when the median message is 20
characters long. See
`docs/superpowers/specs/2026-08-02-chunking-embedding-chromadb-design.md`.

**Privacy note: indexing sends the text of every ingested message to OpenAI's
embeddings API.** Ingestion alone keeps your corpus between Telegram and your own
Postgres; indexing does not. This is a deliberate trade for embedding quality and
zero infrastructure. To keep everything local instead, replace
`build_embeddings()` in `embedding.py` with a local model — it is the only place
the choice is made.

`index` must run after `sync`, which is what `make refresh` guarantees — one cron
entry instead of two staggered ones:

```
0 * * * * cd /path/to/panorama_rag && /usr/bin/make refresh >> refresh.log 2>&1
```

## Development

```bash
make test                       # unit tests (live DB tests skip without TEST_DATABASE_URL)

# To run the DB idempotency tests against a throwaway Postgres (Docker):
docker run --rm -d --name pg-test -e POSTGRES_PASSWORD=postgres -p 55432:5432 postgres:16
export TEST_DATABASE_URL="postgresql://postgres:postgres@localhost:55432/postgres"
uv run pytest tests/test_db_upsert.py -v
docker stop pg-test

# No Docker? `pgserver` (a dev dependency) bundles Postgres binaries — no system
# install. The server stops when the process that created it exits, so start it and
# run pytest in the SAME process:
uv run python - <<'PY'
import os, tempfile, pgserver, pytest
d = tempfile.mkdtemp()
srv = pgserver.get_server(d)
os.environ["TEST_DATABASE_URL"] = srv.get_uri()
try:
    raise SystemExit(pytest.main(["tests/test_db_upsert.py", "tests/test_db_index_reads.py", "-q"]))
finally:
    srv.cleanup()
PY
```

**Never point `TEST_DATABASE_URL` at your real `DATABASE_URL`** — the DB test
fixtures truncate every table.

## Manual smoke test (requires a real account + Supabase)

```bash
make login       # complete phone/code/2FA, paste TG_SESSION into .env
make backfill    # watch progress logs; let it finish (or Ctrl-C midway)
make status      # confirm chats show message counts and [done]
make backfill    # re-run: completed chats are skipped, no duplicates
make sync        # confirm it reports few/zero new messages
```

Verify in Supabase: `SELECT count(*) FROM tg_messages;` is non-zero and stable
across a repeated `sync`.

## Scope

Captures text + metadata only; media is recorded as a type label + file id
reference (no binaries downloaded). Edits are captured opportunistically;
deletions are not tracked. See
`docs/superpowers/specs/2026-06-07-telegram-ingestion-design.md`.
