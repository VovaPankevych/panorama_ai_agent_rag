from panorama_rag.config import Settings, parse_filter


def test_settings_reads_env(monkeypatch):
    monkeypatch.setenv("TG_API_ID", "555")
    monkeypatch.setenv("TG_API_HASH", "abc123")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/db")
    monkeypatch.setenv("BATCH_SIZE", "250")

    s = Settings(_env_file=None)

    assert s.tg_api_id == 555
    assert s.tg_api_hash == "abc123"
    assert s.database_url == "postgresql://u:p@h:5432/db"
    assert s.batch_size == 250
    assert s.flood_sleep_threshold == 60  # default


def test_settings_optional_fields_default_none(monkeypatch):
    monkeypatch.delenv("TG_API_ID", raising=False)
    monkeypatch.delenv("TG_SESSION", raising=False)
    s = Settings(_env_file=None)
    assert s.tg_api_id is None
    assert s.tg_session is None
    assert s.include_chats is None


def test_parse_filter_splits_and_strips():
    assert parse_filter("123, @foo ,456") == {"123", "@foo", "456"}
    assert parse_filter("") == set()
    assert parse_filter(None) == set()


def test_phone_reads_from_env(monkeypatch):
    monkeypatch.setenv("TG_PHONE", "+380638561105")
    s = Settings(_env_file=None)
    assert s.tg_phone == "+380638561105"


def test_indexing_defaults(monkeypatch):
    for var in ("EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS", "CHROMA_COLLECTION",
                "CHUNK_TARGET_TOKENS", "CHUNK_OVERLAP_TOKENS",
                "CHUNK_HARD_GAP_SECONDS", "EMBED_BATCH_SIZE",
                "CHROMA_UPSERT_BATCH", "OPENAI_MAX_RETRIES"):
        monkeypatch.delenv(var, raising=False)

    s = Settings(_env_file=None)

    assert s.embedding_model == "text-embedding-3-large"
    assert s.embedding_dimensions == 3072
    assert s.chroma_collection == "tg_chunks"
    assert s.chunk_target_tokens == 384
    assert s.chunk_overlap_tokens == 76
    assert s.chunk_hard_gap_seconds == 21600
    assert s.embed_batch_size == 128
    assert s.chroma_upsert_batch == 100
    assert s.openai_max_retries == 5


def test_indexing_secrets_default_none(monkeypatch):
    for var in ("OPENAI_API_KEY", "CHROMA_API_KEY", "CHROMA_TENANT", "CHROMA_DATABASE"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(_env_file=None)
    assert s.openai_api_key is None
    assert s.chroma_api_key is None
    assert s.chroma_tenant is None
    assert s.chroma_database is None
