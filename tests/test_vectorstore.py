import pytest

from panorama_rag import vectorstore
from panorama_rag.config import Settings
from panorama_rag.models import Chunk
from tests.fakes import FakeStore


def mk(chunk_id, content_hash, chat_id=-100):
    return Chunk(id=chunk_id, text="text", content_hash=content_hash,
                 metadata={"chat_id": chat_id, "content_hash": content_hash})


# --- diff ---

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


def test_diff_handles_all_four_buckets_at_once():
    chunks = [mk("new", "h0"), mk("same", "h1"), mk("changed", "h3")]
    existing = {"same": "h1", "changed": "h2", "gone": "h9"}
    to_upsert, stale = vectorstore.diff(chunks, existing)
    assert sorted(c.id for c in to_upsert) == ["changed", "new"]
    assert stale == ["gone"]


# --- existing_hashes ---

def test_existing_hashes_reads_content_hash_by_chat():
    store = FakeStore()
    store.docs = {
        "-100:1:3": ("t", {"chat_id": -100, "content_hash": "h1"}),
        "-200:1:3": ("t", {"chat_id": -200, "content_hash": "h2"}),
    }
    assert vectorstore.existing_hashes(store, -100) == {"-100:1:3": "h1"}


def test_existing_hashes_empty_for_unknown_chat():
    assert vectorstore.existing_hashes(FakeStore(), -999) == {}


def test_existing_hashes_pages_past_the_server_get_cap():
    """Chroma Cloud truncates an unbounded Get at 300 records without saying so.

    A chat with more chunks than the cap must still report every stored hash,
    or the diff re-embeds the remainder on every run and never clears its stale
    ids. This is the bug the first live run hit: 2,786 chunks, 300 seen.
    """
    store = FakeStore()
    store.docs = {
        f"-100:{i}:{i}": ("t", {"chat_id": -100, "content_hash": f"h{i}"})
        for i in range(700)
    }
    hashes = vectorstore.existing_hashes(store, -100)
    assert len(hashes) == 700
    assert hashes["-100:699:699"] == "h699"


def test_existing_hashes_fails_loudly_on_a_lower_tenant_quota():
    """Get quotas are per-tenant. If one is below our page size, the run must
    error rather than quietly read a partial index — silent truncation is the
    failure mode this pagination exists to prevent."""
    store = FakeStore(max_get=50)
    store.docs = {
        f"-100:{i}:{i}": ("t", {"chat_id": -100, "content_hash": f"h{i}"})
        for i in range(120)
    }
    with pytest.raises(RuntimeError, match="Quota exceeded"):
        vectorstore.existing_hashes(store, -100)


# --- batching ---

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


def test_upsert_preserves_text_and_metadata():
    store = FakeStore()
    chunk = Chunk(id="x", text="hello world", content_hash="h",
                  metadata={"chat_id": -100, "content_hash": "h", "n_messages": 2})
    vectorstore.upsert_chunks(store, [chunk], batch_size=100)
    text, metadata = store.docs["x"]
    assert text == "hello world"
    assert metadata["n_messages"] == 2


def test_delete_batches_and_noops_on_empty():
    store = FakeStore()
    store.docs = {f"c{i}": ("t", {"chat_id": -100}) for i in range(150)}
    vectorstore.delete_ids(store, [f"c{i}" for i in range(150)], batch_size=100)
    assert [n for kind, n in store.calls if kind == "delete"] == [100, 50]
    vectorstore.delete_ids(store, [], batch_size=100)
    assert len([c for c in store.calls if c[0] == "delete"]) == 2


# --- collection guard ---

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
    with pytest.raises(RuntimeError, match="incompatible"):
        vectorstore.verify_collection(store, s)


def test_verify_collection_rejects_dimension_mismatch():
    s = Settings(_env_file=None, embedding_model="text-embedding-3-large",
                 embedding_dimensions=3072)
    store = FakeStore(collection_metadata={"embedding_model": "text-embedding-3-large",
                                           "embedding_dimensions": 1536})
    with pytest.raises(RuntimeError, match="incompatible"):
        vectorstore.verify_collection(store, s)


def test_verify_collection_tolerates_missing_metadata():
    s = Settings(_env_file=None)
    vectorstore.verify_collection(FakeStore(collection_metadata=None), s)  # must not raise


# --- build_store credential validation ---

def test_build_store_requires_chroma_credentials():
    s = Settings(_env_file=None, chroma_api_key=None, chroma_tenant=None,
                 chroma_database=None)
    with pytest.raises(RuntimeError, match="CHROMA_API_KEY"):
        vectorstore.build_store(s, embeddings=None)


def test_build_store_names_every_missing_credential():
    s = Settings(_env_file=None, chroma_api_key="k", chroma_tenant=None,
                 chroma_database=None)
    with pytest.raises(RuntimeError) as err:
        vectorstore.build_store(s, embeddings=None)
    assert "CHROMA_TENANT" in str(err.value)
    assert "CHROMA_DATABASE" in str(err.value)
    assert "CHROMA_API_KEY" not in str(err.value)
