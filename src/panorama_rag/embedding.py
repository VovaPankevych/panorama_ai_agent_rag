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
