"""Chroma Cloud edge: collection wiring, hash diffing, batched upsert/delete."""

import asyncio
import logging

from langchain_chroma import Chroma
from langchain_core.documents import Document

from .config import Settings
from .embedding import build_embeddings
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


# Chroma Cloud enforces a per-tenant quota on Get and silently truncates an
# unbounded request to it — a chat with 2,786 chunks came back with 300 and the
# rest were re-embedded on every run. Page explicitly at the quota instead.
# Raising this requires a quota increase, or the request errors outright.
GET_PAGE_SIZE = 300


def existing_hashes(store, chat_id: int) -> dict[str, str]:
    """Chunk id -> stored content hash, for one chat.

    `include` is metadatas-only on purpose: the diff needs ids and hashes, and
    pulling documents and 3072-dimension vectors would dominate the run time.
    """
    hashes: dict[str, str] = {}
    offset = 0
    while True:
        result = store.get(where={"chat_id": chat_id}, include=["metadatas"],
                           limit=GET_PAGE_SIZE, offset=offset)
        ids = result["ids"]
        for doc_id, metadata in zip(ids, result["metadatas"]):
            hashes[doc_id] = (metadata or {}).get("content_hash")
        if len(ids) < GET_PAGE_SIZE:
            return hashes
        offset += len(ids)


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
    """Embed and store.

    Batched manually: langchain_chroma's add_texts calls collection.upsert (which
    gives the overwrite semantics this design depends on) but, unlike from_texts
    and update_documents, does not split against the server's max batch size.
    """
    for batch in _batches(chunks, batch_size):
        store.add_documents(
            documents=[Document(page_content=c.text, metadata=c.metadata)
                       for c in batch],
            ids=[c.id for c in batch],
        )


def delete_ids(store, ids: list[str], batch_size: int) -> None:
    for batch in _batches(ids, batch_size):
        store.delete(ids=batch)


async def build_store_async(settings: Settings) -> Chroma:
    """Construct the store off the event loop, then verify it.

    `Chroma(...)` calls get_or_create_collection synchronously, so building it
    inside an async server would block the loop. Searches themselves are async
    (`asimilarity_search_with_relevance_scores`); only this one-time construction
    needs the thread.
    """
    store = await asyncio.to_thread(build_store, settings, build_embeddings(settings))
    verify_collection(store, settings)
    return store
