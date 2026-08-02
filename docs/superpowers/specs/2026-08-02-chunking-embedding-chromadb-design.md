# Chunking, Embedding & ChromaDB Indexing — Design Spec

- **Date:** 2026-08-02
- **Project:** `panorama_rag`
- **Status:** Approved (design phase) — ready for implementation planning
- **Scope:** Sub-project 2 of the RAG system. Covers steps 2–3 of the pipeline (chunking, embeddings, vector storage). Builds on the ingestion layer specified in `2026-06-07-telegram-ingestion-design.md`.

---

## 1. Goal

Turn the Telegram messages already in Supabase Postgres into retrievable vector chunks in **Chroma Cloud**, using **LangChain** as the framework and **OpenAI `text-embedding-3-large`** for embeddings. The result is a populated, incrementally-maintainable vector collection that the retrieval layer (step 4) and answer generation layer (step 5) will consume.

### In scope
- A chunking strategy purpose-built for short, bursty chat messages.
- Embedding generation via `langchain_openai.OpenAIEmbeddings`.
- Storage in Chroma Cloud via `langchain_chroma.Chroma`.
- An `index` CLI command that is idempotent, resumable, and cheap to re-run.
- Content-hash diffing so unchanged chunks are never re-embedded.

### Out of scope (this spec)
- **Retrieval / search interface** — step 4, separate spec. (A minimal smoke-test path is noted under Success Criteria only as verification that the index works.)
- **LLM answer generation, prompting, chains** — step 5, separate spec.
- Re-ranking, hybrid/BM25 search, query rewriting.
- Contextual retrieval (LLM-generated chunk summaries) — see Non-Goals.
- Any change to the ingestion layer or the Postgres schema.

---

## 2. Corpus Profile (measured, not assumed)

Every decision below is grounded in the actual corpus as of 2026-08-02. These numbers were measured directly against the production Postgres.

| Metric | Value |
|---|---|
| Messages | 25,201 (21,903 with text) |
| Usable after dropping service messages | 25,117 |
| Total rendered tokens (`cl100k_base`) | 925,782 |
| **Median message length** | **20 chars** (avg 40, p95 131, max 4,090) |
| Messages ≤ 40 chars | 16,754 of 21,903 |
| Chats | 173 (1 group, 170 users, 2 channels) |
| **Concentration** | **86% of all messages are in one 10-sender group** (21,721) |
| **Burstiness** | **73% of messages arrive < 60s after the previous one** |
| Language | Cyrillic in 20,727 of 21,903 text messages |
| Replies | 3,758 (682 nested) |
| Media messages | 4,218 |
| Service messages | 84 |
| Span | 2025-04-04 → 2026-08-02 |

Three consequences drive the whole design:

1. **Per-message chunking is unusable.** A 20-character message ("ок", "во сколько?") carries no standalone semantic content. Embedding one produces a noise vector that pollutes retrieval.
2. **The corpus is tiny.** ~926K tokens costs **$0.12** to embed in full with `text-embedding-3-large`. Cost is not a design constraint, so we optimise purely for retrieval quality and accept free re-embedding when tuning.
3. **Cyrillic tokenises at roughly one token per character**, ~4× worse than English. Token budgets must be computed with a real tokeniser, never estimated from character counts.

---

## 3. Locked Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Chunking strategy | **Gap-bounded token packing** (approach A) | Matches the measured burst structure; keeps a question and its answer in one chunk |
| Chunk target | **384 tokens**, 76-token overlap (20%), 6h hard gap | Best measured result: 3,454 chunks, median 352 tokens, only **7.2% single-message chunks** |
| Framework | **LangChain** (`langchain-core`, `langchain-openai`, `langchain-chroma`) | Requested; pays off directly in steps 4–5 (`.as_retriever()`, LCEL) |
| Chunker | **Custom**, emitting `langchain_core.documents.Document` | No LangChain splitter understands message boundaries, senders, or time gaps |
| Embedding model | **OpenAI `text-embedding-3-large`**, 3072 dims | Strong multilingual/Russian; $0.12 for the whole corpus; key already provisioned |
| Vector store | **Chroma Cloud** via `chromadb.CloudClient` | User has an API key and a hosted instance |
| Update model | **Full re-chunk + content-hash skip** | Incremental economics with rebuild simplicity; no watermark bookkeeping |
| Chunk ID | `{chat_id}:{first_message_id}:{last_message_id}` | Deterministic and content-derived, so re-runs are idempotent |
| Scope of indexing | All 173 dialogs | User wants personal memory across DMs as well as the team group |

### Rejected alternatives

- **Reply-thread chunking** — only 15% of messages carry `reply_to_message_id`, and in a 10-person group people routinely answer without using reply. Would need gap-bounded packing as a fallback for the other 85% anyway. Reply links are retained as message-level context, not used as chunk boundaries.
- **Semantic / similarity-based chunking** — requires per-message embeddings to detect similarity drops, but with a 20-character median those embeddings are noise, so the boundary signal is meaningless. Doubles embedding work to produce worse boundaries.
- **`RecursiveCharacterTextSplitter`** or any character/separator splitter — splits a concatenated transcript blind to speaker turns, cutting mid-exchange and destroying the question-with-its-answer property.
- **30-minute session boundary** — intuitive but measurably harmful: it fires constantly on bursty chat and orphans 16–22% of chunks as single messages, versus 7.2% at 6 hours.

### Measured parameter selection

Simulated over the real corpus. `1-msg%` is the share of chunks containing a single isolated message — the failure mode being minimised:

| target | overlap | hard gap | chunks | median tok | **1-msg%** |
|---|---|---|---|---|---|
| 256 | 0 | 30 min | 5,426 | 196 | 21.6% |
| 384 | 0 | 30 min | 4,301 | 211 | 19.3% |
| 384 | 76 | 30 min | 4,453 | 226 | 16.2% |
| 384 | 0 | 6 h | 3,166 | 347 | 11.6% |
| **384** | **76** | **6 h** | **3,454** | **352** | **7.2%** ← chosen |
| 512 | 102 | 6 h | 2,769 | 464 | 8.1% |

The residual 7.2% is largely irreducible: it is dominated by the 170 private chats that genuinely contain only one or two messages.

**Actual output of the implemented chunker** (measured 2026-08-02, after correcting the token accounting to include the newline that joins rendered lines — the simulation above undercounted by ~7%):

| Metric | Value |
|---|---|
| Chunks | **3,790** (all ids unique — no collisions) |
| Median / p95 / max tokens | 374 / 403 / 2,552 |
| Single-message chunks | **255 (6.7%)** — better than the simulated 7.2% |
| Total tokens incl. overlap | 1,241,147 |
| Embedding cost | **$0.16** |
| Chats producing chunks | 163 of 173 (10 have no indexable messages) |

---

## 4. Architecture

Mirrors the ingestion layer's existing split: a pure core with I/O isolated at the edges and a single orchestrator.

| Module | Responsibility | Purity |
|---|---|---|
| `chunking.py` | Messages → `Document`s. Gap-bounded packing, overlap carry, rendering, deterministic IDs, content hashing | **Pure — no I/O, no API key needed** |
| `embedding.py` | Factory returning a configured `OpenAIEmbeddings` | I/O edge (thin) |
| `vectorstore.py` | Chroma Cloud client + collection; existing-ID/hash fetch; batched upsert; delete | I/O edge |
| `indexer.py` | Orchestrator: per chat → read → chunk → diff → upsert → delete | — |

Extended existing modules:

| Module | Change |
|---|---|
| `models.py` | Add `IndexMessage` (a message joined to its sender's display name) |
| `db.py` | Add `iter_chats_for_indexing()` and `fetch_messages_for_indexing(chat_id)` |
| `config.py` | Add the settings in §8 |
| `cli.py` | Add the `index` command |

`chunking.py` is pure for the same reason `transform.py` is: the subtle logic — packing, overlap carry, hard-break suppression — becomes fully unit-testable with plain fixtures, no network, no DB, no API key. `embedding.py` exposes one narrow surface so swapping to a local model later is a new implementation rather than a rewrite.

### Project structure (additions only)

```
src/panorama_rag/
  chunking.py  embedding.py  vectorstore.py  indexer.py
tests/
  test_chunking.py  test_embedding.py  test_vectorstore.py  test_indexer.py
```

---

## 5. Chunking Strategy

### Algorithm

Per chat, messages in `(date, message_id)` order:

```
cur = [], cur_tokens = 0, prev_date = None
for m in messages:
    gap = (m.date - prev_date).seconds if prev_date else 0
    prev_date = m.date
    if cur and (gap > HARD_GAP or cur_tokens + m.tokens > TARGET):
        emit(cur)
        if gap > HARD_GAP:
            cur, cur_tokens = [], 0            # hard break: no overlap carried
        else:
            cur, cur_tokens = tail(cur, OVERLAP)  # soft break: carry trailing tokens
    cur.append(m); cur_tokens += m.tokens
if cur: emit(cur)
```

**Overlap is carried only across soft (size-driven) breaks, never across hard (gap-driven) breaks.** A gap over six hours marks a genuinely different conversation; carrying context across it would pollute both chunks.

`tail(cur, OVERLAP)` carries **whole messages only** — the longest suffix of `cur` whose cumulative token count does not exceed `OVERLAP`. A message is never truncated to fit the overlap budget, so the carried context is always readable. If the final message alone exceeds `OVERLAP`, nothing is carried.

### Message eligibility

Applied before packing:

- **Dropped:** service messages (`is_service = true`, 84 rows); messages whose rendered body is empty after media handling.
- **Kept:** everything else, including media messages, which render with an inline placeholder so an image stays anchored to the words around it.

### Token counting

`tiktoken.get_encoding("cl100k_base")` — the encoding used by `text-embedding-3-*`. Counted on the **rendered line**, not the raw text, so timestamps and sender names are inside the budget.

### Oversized single messages

A message is never split. The longest in the corpus is 4,090 characters (≈4,100 tokens), which with header and overlap stays well under the model's 8,192-token limit. Splitting mid-message would break the speaker-turn invariant that makes the chunk readable. A defensive guard truncates any single rendered line exceeding `8192 - header_tokens` and logs a warning; this is not expected to fire.

---

## 6. Chunk Contract

### Rendered text (this is what is embedded)

```
Chat: Panorama Team (group) · 2026-07-14
[07-14 18:03] Anton: во сколько корт?
[07-14 18:04] Vlad: в 20:00, я забронировал
[07-14 18:05] Anton: [photo] ок
```

The header carries chat identity and date into the vector itself, which is what makes cross-chat personal-memory queries work without depending solely on metadata filters.

**Sender display name**, resolved from `tg_senders` in order: `"{first_name} {last_name}".strip()` → `@{username}` → `user{sender_id}` → `unknown` (when `sender_id` is NULL).

**Body composition**, in order: a `[fwd]` prefix when `forward_origin` is set; a `[{media_type}]` prefix when `media_type` is set; then the message text. Stripped; the message is dropped if the result is empty.

### Chunk ID

`{chat_id}:{first_message_id}:{last_message_id}`

Deterministic and content-derived. Re-running produces identical IDs, which is what makes the hash-skip and the stale-delete work without any stored bookkeeping. IDs remain stable across chunk-parameter changes for any chunk whose boundaries did not move.

### Content hash

`sha256(rendered_text).hexdigest()[:16]`, stored in metadata. A chunk is re-embedded only when this differs from what Chroma holds. Hashing the rendered text alone is sufficient — any change to rendering, parameters, or the underlying messages changes the text, and therefore the hash.

### Metadata schema

Chroma metadata values must be `str` / `int` / `float` / `bool` — **no `None`, no lists**. All fields below are always populated.

| Key | Type | Notes |
|---|---|---|
| `chat_id` | int | |
| `chat_type` | str | `user` / `group` / `supergroup` / `channel` |
| `chat_title` | str | `""` when NULL in Postgres |
| `date_start` | str | ISO 8601, for human-readable results |
| `date_end` | str | ISO 8601 |
| `date_start_ts` | int | **epoch seconds** — Chroma `where` supports numeric `$gte`/`$lte`, so this is what makes time-range filtering work |
| `date_end_ts` | int | epoch seconds |
| `first_message_id` | int | lets step 4 jump back to Postgres for surrounding context |
| `last_message_id` | int | |
| `n_messages` | int | |
| `senders` | str | comma-joined unique display names, first-appearance order (lists unsupported). **Informational — for display and debugging, not intended as a filter key**, since a display name may itself contain a comma |
| `has_media` | bool | |
| `content_hash` | str | drives the re-embed decision |

### Collection guard

The collection is created with `metadata={"embedding_model": ..., "embedding_dimensions": ...}`. On every run the indexer verifies this matches config and **fails loudly** if not, because a model or dimension change silently produces vectors incompatible with those already stored — which the content hash cannot detect. Remedy stated in the error: use a new `CHROMA_COLLECTION` or run `--rebuild`.

---

## 7. Data Flow

### `panorama-rag index [--chat X] [--dry-run] [--rebuild]`

Processes **one chat at a time** so memory stays flat regardless of corpus size.

1. Read the chat's messages from Postgres in `(date, message_id)` order, joined to `tg_senders` for display names.
2. Chunk them — pure, no I/O — producing `Document`s plus IDs and hashes.
3. Fetch what Chroma already holds for that chat:
   `store.get(where={"chat_id": chat_id}, include=["metadatas"])`
   `include` is restricted to metadatas deliberately: the diff needs only IDs and `content_hash`, and against a remote store pulling documents and 3072-dimension vectors for ~2,000 chunks would dominate the run time.
4. Diff into three buckets:
   - **stale** = existing IDs absent from the desired set (old parameters, edited or deleted messages)
   - **to upsert** = new IDs, plus IDs whose `content_hash` changed
   - **unchanged** = skipped entirely, zero API calls
5. `store.add_documents(documents=..., ids=...)` for the upsert set, **in batches of `CHROMA_UPSERT_BATCH`**. Embedding happens inside this call via the configured `OpenAIEmbeddings`.
6. `store.delete(ids=stale)`.
7. Log per chat: total / upserted / skipped / deleted.

**Step 5 must precede step 6.** Upserting before deleting means a crash mid-chat never leaves a gap in the index — at worst it leaves a stale chunk that the next run removes.

**Manual batching in step 5 is required.** `langchain_chroma`'s `add_texts` calls `collection.upsert` (giving the overwrite semantics this design depends on) but, unlike `from_texts` and `update_documents`, it does **not** split against the server's maximum batch size. Handing it all 3,790 chunks at once would fail against Chroma Cloud.

### Flags

- `--dry-run` — prints sample rendered chunks and the diff counts, makes **zero** OpenAI and zero Chroma write calls. Mirrors the existing `preview` command.
- `--rebuild` — ignores stored hashes and re-embeds the chat from scratch. Used after changing chunk parameters or the embedding model.
- `--chat X` — restrict to one chat id or `@username`, reusing `config.parse_filter` conventions. `INCLUDE_CHATS` / `EXCLUDE_CHATS` are honoured as in ingestion.

### Expected first run

3,790 chunks, 1.24M tokens including overlap, **≈$0.16** (measured against the real corpus). Every subsequent run costs approximately nothing, since only chats with new or edited messages produce changed hashes.

---

## 8. Configuration & Security

Added to `config.py` (pydantic-settings) and `.env.example`:

| Var | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | — | **Secret.** Already provisioned |
| `EMBEDDING_MODEL` | `text-embedding-3-large` | |
| `EMBEDDING_DIMENSIONS` | `3072` | `3-large` supports Matryoshka truncation; 1536 halves payload and storage at minor quality cost |
| `CHROMA_API_KEY` | — | **Secret.** Chroma Cloud |
| `CHROMA_TENANT` | — | Chroma Cloud tenant |
| `CHROMA_DATABASE` | — | Chroma Cloud database |
| `CHROMA_COLLECTION` | `tg_chunks` | |
| `CHUNK_TARGET_TOKENS` | `384` | |
| `CHUNK_OVERLAP_TOKENS` | `76` | |
| `CHUNK_HARD_GAP_SECONDS` | `21600` | 6 hours |
| `EMBED_BATCH_SIZE` | `128` | Passed to `OpenAIEmbeddings(chunk_size=...)` |
| `CHROMA_UPSERT_BATCH` | `100` | Manual batching for `add_documents` |
| `OPENAI_MAX_RETRIES` | `5` | Passed to `OpenAIEmbeddings(max_retries=...)` |

### Security posture

Two new secrets, handled exactly as `TG_SESSION` and `DATABASE_URL` already are: `.env` only (gitignored), never logged, never committed. `.env.example` carries placeholders.

The material new fact, which belongs in the README: **indexing sends the text of every ingested message to OpenAI's embeddings API.** Ingestion until now kept the corpus entirely between Telegram and the user's own Postgres. This is an informed, explicit trade-off — the alternative (a local embedding model) was considered and rejected in favour of quality and zero infrastructure. It must be stated plainly rather than left implicit.

### Dependencies added

`langchain-openai` (1.4.1), `langchain-chroma` (1.1.0), `chromadb` (1.5.9), `tiktoken`. `langchain-core` (1.5.3) arrives transitively.

The `langchain` meta-package is deliberately **not** added: its value is chains, agents, and retrievers, which is step 4–5 work. `langchain-text-splitters` is not needed, since the chunker is custom.

---

## 9. Error Handling & Resumability

The governing property is that **the pipeline is idempotent and resumable by construction**. Deterministic IDs plus content hashing mean a crashed run is repaired simply by re-running it, and only unfinished work is paid for again. No checkpoints, no watermarks, no state table.

- **Per-chat isolation** — `try` / `except` with `log.exception` and continue, the same pattern `run_backfill` already uses. One bad chat must not abort the run.
- **OpenAI rate limits and transient 5xx** — `OpenAIEmbeddings(max_retries=...)` handles backoff; the per-chat handler catches what escapes.
- **Chroma Cloud network failures** — bounded retry with exponential backoff per batch. A remote store makes network failure the expected case, not an exotic one.
- **Upsert-before-delete ordering** — a crash never leaves a hole; at worst a stale chunk survives until the next run.
- **Empty chats** — skipped and logged, not an error.
- **Model/dimension mismatch** — fails loudly at startup via the collection guard (§6) rather than silently corrupting the collection.
- **Ctrl-C** — the current chat's batch finishes, then exit; the next run resumes with a no-op for everything already stored.

---

## 10. Testing Strategy

TDD, following the existing layout (`tests/fakes.py` plus one module per source module). No live OpenAI or live Chroma in the default run — consistent with the existing convention of skipping DB tests without `TEST_DATABASE_URL`.

**`test_chunking.py`** — the bulk of the value, and needs no fakes at all because the module is pure:
- packing respects `CHUNK_TARGET_TOKENS`
- a gap over `CHUNK_HARD_GAP_SECONDS` forces a break
- overlap carries the correct trailing tokens across a soft break
- overlap is **not** carried across a hard break
- a single-message chat yields exactly one chunk
- service messages dropped; empty-after-render messages dropped
- media renders as `[photo]`-style placeholder; `has_media` set
- sender display-name fallback chain (full name → username → `user{id}` → `unknown`)
- determinism: identical input yields identical IDs and hashes
- an oversized single message is not split, and the truncation guard fires only past the model limit
- metadata contains no `None` and no list values (the Chroma constraint)

**`test_vectorstore.py`** — the other genuinely important one, since a diff bug either silently costs money or leaves stale results in search. With a fake collection in `tests/fakes.py`: new / changed / unchanged / stale classification; upsert batching splits at `CHROMA_UPSERT_BATCH`; the collection guard rejects a model mismatch.

**`test_embedding.py`** — fake embeddings client; verifies configuration passthrough (model, dimensions, batch size, retries).

**`test_indexer.py`** — fakes wired together: unchanged chunks trigger **zero** embed calls; stale IDs are deleted; upsert is called before delete; a chat that raises does not abort the run.

**Manual smoke test** — `index --dry-run` against real Postgres, then a real `index` run, then verifying counts, then a second `index` run showing everything skipped.

---

## 11. Non-Goals & Future Enhancements

Deferred, noted so the boundary is explicit:

- **Retrieval, search, re-ranking, hybrid/BM25** — step 4, its own spec.
- **LLM answer generation, prompting, chains, memory** — step 5, its own spec.
- **Contextual retrieval** — prepending an LLM-generated one-line summary to each chunk before embedding. Meaningful recall gains for roughly $2 at this corpus size, but non-deterministic and premature: it should follow observation of real queries failing, not precede it. This is the most likely v2 upgrade.
- **Media enrichment** — transcribing voice messages or OCR'ing images would add substantial retrievable content (4,218 media messages currently contribute only a placeholder). Depends on the ingestion layer downloading binaries, which it deliberately does not.
- **Local embedding model** — considered and rejected for v1; the narrow `embedding.py` interface keeps the swap cheap should the privacy trade-off be revisited.
- **Multiple collections / per-chat namespacing** — unnecessary at 3,790 chunks.

---

## 12. Success Criteria

1. `index --dry-run` prints readable, correctly-rendered sample chunks and accurate diff counts without making any OpenAI or Chroma write call.
2. A first full `index` run populates Chroma Cloud with approximately 3,790 chunks at a cost near $0.16.
3. Re-running `index` immediately afterwards embeds **zero** chunks and reports everything skipped.
4. Running `sync` to ingest new messages, then `index`, embeds only the affected chats' changed chunks.
5. Changing a chunk parameter and running `index --rebuild` replaces that chat's chunks with no orphans left behind.
6. A chat that errors is skipped with a logged exception; the run completes.
7. Configuring a different `EMBEDDING_MODEL` against an existing collection fails loudly with an actionable message rather than corrupting it.
8. All metadata values in the collection are non-null scalars.
9. No secrets appear in logs or git; the README states plainly that indexing sends message text to OpenAI.
10. Unit tests for `chunking.py`, `vectorstore.py` diff logic, `embedding.py`, and `indexer.py` pass without network access.
