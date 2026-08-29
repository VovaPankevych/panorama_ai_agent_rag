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

make ask Q="what did the team decide about the launch?"   # -> chat archive
make ask Q="show me today's bookings"                    # -> studio API
make chat          # REPL; follow-up questions keep context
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

## Asking questions (RAG step 4)

`ask` and `chat` run a LangChain agent over the indexed history. The agent has two
tools — `search_chat_history` (semantic search with optional chat and date
filters) and `list_chats` — and short-term memory, so follow-up questions resolve
against earlier turns within a session.

```bash
make ask Q="що обговорювали про магазин взуття?"
make ask Q="..." ARGS="--json"           # structured response as JSON
make ask Q="..." ARGS="--debug-scores"   # every retrieved chunk's relevance
make chat                                # multi-turn
```

### Web chat UI

Two processes, two terminals:

```bash
make ui-install    # once: scaffolds ui/ (Next.js Agent Chat UI) and installs it
make serve         # terminal 1: agent server on http://localhost:2024
make ui            # terminal 2: chat UI on http://localhost:3000
```

The UI connects to graph id `panorama_rag` at `http://localhost:2024` (set in
`ui/.env.local`). No LangSmith key is needed for a local server. Threads are
persisted by the agent server, so conversations survive a page reload.

One setting in `make serve` is load-bearing, documented in the Makefile:
`DISABLE_TRUSTSTORE=true`. The server otherwise verifies TLS through macOS
Security, which rejects Supabase's pooler certificate; this reverts to the
standard certifi bundle the CLI already uses — certificates are still verified.

(`--allow-blocking` used to be needed too. Retrieval and the booking tools are
both async now, so the event loop is never blocked and the flag is gone.)

### Two sources, one router

The agent answers from **two** sources and a LangGraph supervisor picks which:

```
                     ┌─► archive_agent   Telegram conversations (Chroma)
question ─► route ───┼─► bookings_agent  Panorama Studio API (via panorama_mcp)
                     └─► out_of_scope    refused without running an agent
```

`route` is one cheap classification call (`ROUTER_MODEL`, default `gpt-5-mini`).
Routing the refusal at the supervisor means "what's the weather" costs one small
call instead of a full agent run that ends in a refusal.

The bookings specialist reaches the studio API through **`panorama_mcp/`**, a uv
workspace member in this repo, loaded over stdio as 11 read-only tools:
`get_bookings`, `get_booking`, `search_clients`, `get_clients`, `get_client`,
`get_statistics`, `get_halls`, `get_available_slots`, `get_available_dates`,
`get_equipment`, `get_booking_comments`.

**Authentication and 401s.** `panorama_mcp` logs in with `PANORAMA_EMAIL` /
`PANORAMA_PASSWORD` and, when the API returns 401, re-logs in under a lock and
retries the call once.

Each tool call opens its own short-lived MCP session, so every call starts from a
fresh login and a token can never go stale — 401-on-expiry cannot happen, and the
MCP's retry still covers a token revoked mid-call. Measured cost of that: about
**0.65s per tool call**, inside answers that take ~9s end to end.

Holding one session open for the process lifetime would avoid even that, and was
tried — it does not work here. `client.session()` is an anyio task group, and
entering it in the graph factory's task while the server exits it from another
raises *"Attempted to exit a cancel scope that isn't the current task's current
cancel scope"*, after which every tool call fails with `ClosedResourceError`. It
passes in a plain script and dies under the ASGI server. See the note at the top
of `booking_tools.py`. To get a long-lived login back, run panorama_mcp as an
HTTP server and set `transport: "http"` — that needs a third process, so it is
not the default.

Configuration lives in this project's `.env`:

```
PANORAMA_BASE_URL=https://api.panorama-studio.com.ua
PANORAMA_EMAIL=...
PANORAMA_PASSWORD=...
PANORAMA_TIMEOUT=30
```

These are forwarded into the MCP subprocess and **win over `panorama_mcp/.env`**.
Leave a line blank to fall through to that file instead — the server is started
with its own directory as the working directory, which is what keeps that
fallback working. `panorama_mcp/.env` is still what a standalone or deployed
run of the MCP uses, so the credentials exist in both places; edit this one.

### panorama_mcp lives here now

`panorama_mcp/` is a uv workspace member, so `uv sync` installs both packages
into one venv and the agent launches the server as `python -m panorama_mcp` on
this same interpreter — no second environment to resolve.

```bash
make test        # both suites: panorama_rag (170) then panorama_mcp (62)
make test-mcp    # just the MCP suite
```

They run as two pytest invocations, not one: both suites live in a package called
`tests` and both contain `fakes.py` and `test_config.py`, so a single run collides
on module names.

**Deploying the public server.** `../panorama_mcp` is still the standalone repo
Vercel builds, and this copy is where development happens. To ship a change:

```bash
make sync-mcp ARGS="--dry-run"   # review first
make sync-mcp                    # copy out, prints git status in the deploy repo
```

then commit and push in `../panorama_mcp`. The sync excludes that repo's `.git`,
`.venv`, `.env` and `uv.lock`, so only source moves. The two copies drift until
you run it — that is the trade-off of keeping the deploy source separate.

**Read-only.** The studio API exposes create/update/pay/delete endpoints; the MCP
deliberately exposes none of them. The assistant answers *about* bookings and
cannot change one.

**Known limitation.** A question spanning both sources ("the client from the
shoe-store chat — did they book a hall?") routes to exactly one specialist and
will come back partial. A `both` destination that fans out and merges is the
upgrade path.

### The response is structured, and its shape depends on the question

The agent must answer with one of three schemas (`schemas.py`), and it picks
which one fits:

| Shape | When | Fields |
|---|---|---|
| `FactualAnswer` | a specific question | `answer`, `citations`, `confidence` |
| `ConversationSummary` | "summarize", "what was discussed" | `summary`, `key_points`, `participants`, `period`, `citations` |
| `StudioDataAnswer` | bookings, clients, halls, revenue | `answer`, `records`, `tools_used` |
| `NoInfo` | out of scope, or not found | `reason`, `message` |

Every answer carries citations pointing at the chunks it used, so you can trace a
claim back to the conversation and timestamp it came from.

`ToolStrategy` delivers that structured object through an artificial tool call,
which leaves the final `AIMessage` empty — so a chat UI rendering `messages`
would show a blank bubble. The `append_rendered_answer` hook in `agent.py` writes
the rendered answer back into the message stream, which is what makes the web UI
display anything at all. `rendering.render()` is shared with the CLI so the two
surfaces cannot drift.

### How out-of-scope questions are rejected

`NoInfo` is one of the three schemas, so a refusal is structured data
(`reason="out_of_scope"` or `"not_in_history"`), not prose that merely sounds
like one.

The enforcement is **mostly the model's judgment, deliberately**. The obvious
design — reject anything whose retrieval relevance is too low — does not work
here, and it is worth knowing why. Scores are `1 - l2_distance/sqrt(2)`, and
measured against this corpus the in-scope and out-of-scope bands *overlap*:

```
"магазин взуття"  (in scope, Ukrainian)   0.311
"shoe store"      (in scope, English)     0.152
"weather in Kyiv" (OUT of scope)          0.236   <-- outranks a real question
"president of France" (OUT of scope)     -0.294
```

The archive is Ukrainian, so an English question about it scores *below* an
out-of-scope question that happens to mention Kyiv. No single threshold separates
them. `RETRIEVAL_MIN_RELEVANCE` is therefore set to `0.0` and only trims the
absurd tail; the system prompt makes the model reject outside-world questions
before searching, and judge whether the excerpts actually answer the question
after searching. Re-measure with `--debug-scores` if the corpus changes
character.

The same measurement is why the search tool tells the model to retry queries in
Ukrainian or Russian when English results look weak.

**Privacy note: asking sends retrieved message text to OpenAI**, in the chat
completion as well as the embedding call. This extends the trade already made for
indexing. `agent.build_model()` is the only place the provider is chosen.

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
