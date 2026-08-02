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

    existing = {} if (rebuild or dry_run) else vectorstore.existing_hashes(store, chat.id)
    to_upsert, stale = vectorstore.diff(chunks, existing)
    stats = IndexStats(chunks=len(chunks), upserted=len(to_upsert),
                       skipped=len(chunks) - len(to_upsert), deleted=len(stale))

    if dry_run:
        log.info("[dry-run] chat id=%s chunks=%s would-embed=%s",
                 chat.id, stats.chunks, stats.upserted)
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
