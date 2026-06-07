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
