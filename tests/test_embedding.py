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


def test_build_embeddings_honours_non_default_dimensions():
    s = Settings(_env_file=None, openai_api_key="sk-test", embedding_dimensions=1536)
    assert build_embeddings(s).dimensions == 1536


def test_build_embeddings_requires_api_key():
    s = Settings(_env_file=None, openai_api_key=None)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        build_embeddings(s)
