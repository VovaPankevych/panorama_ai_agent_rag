from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # Telegram
    tg_api_id: int | None = None
    tg_api_hash: str | None = None
    tg_session: str | None = None
    tg_phone: str | None = None

    # Database
    database_url: str | None = None

    # Dialog filtering (comma-separated chat ids or @usernames)
    include_chats: str | None = None
    exclude_chats: str | None = None

    # Tuning
    batch_size: int = 500
    inter_batch_delay: float = 0.0
    flood_sleep_threshold: int = 60

    # Embeddings (OpenAI)
    openai_api_key: str | None = None
    embedding_model: str = "text-embedding-3-large"
    embedding_dimensions: int = 3072
    embed_batch_size: int = 128
    openai_max_retries: int = 5

    # Vector store (Chroma Cloud)
    chroma_api_key: str | None = None
    chroma_tenant: str | None = None
    chroma_database: str | None = None
    chroma_collection: str = "tg_chunks"
    chroma_upsert_batch: int = 100

    # Agent (retrieval + chat model)
    chat_model: str = "gpt-5.1"
    # Routing is a classification, not a reasoning task — a small model is enough
    # and keeps the extra supervisor hop cheap.
    router_model: str = "gpt-5-mini"
    retrieval_k: int = 8
    # A floor, not a scope filter. Scores are 1 - l2_distance/sqrt(2), and the
    # in/out-of-scope bands overlap on this corpus, so this only trims the absurd
    # tail (measured: unrelated general-knowledge queries score below zero).
    # Judging relevance is the model's job — see agent.SYSTEM_PROMPT.
    retrieval_min_relevance: float = 0.0
    agent_tool_call_limit: int = 8

    # Panorama Studio bookings API, reached through the panorama_mcp server.
    # Credentials are passed into the MCP subprocess; if unset here it falls back
    # to the ones already in panorama_mcp/.env.
    panorama_email: str | None = None
    panorama_password: str | None = None
    panorama_base_url: str | None = None
    panorama_timeout: float | None = None
    panorama_mcp_path: str = "panorama_mcp"

    # Chunking — values measured against the real corpus, see the design spec
    chunk_target_tokens: int = 384
    chunk_overlap_tokens: int = 76
    chunk_hard_gap_seconds: int = 21600  # 6 hours

    # Client identity sent to Telegram on connect. Telethon's defaults advertise the
    # library and host ("PC 64bit" / Telethon version), which Telegram's anti-abuse
    # checks can flag. Stable, plain values present a cleaner, consistent client.
    device_model: str = "Panorama RAG"
    system_version: str = "1.0"
    app_version: str = "0.1.0"
    lang_code: str = "en"


def parse_filter(value: str | None) -> set[str]:
    if not value:
        return set()
    return {part.strip() for part in value.split(",") if part.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
