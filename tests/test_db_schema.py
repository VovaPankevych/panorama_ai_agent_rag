"""DB-free checks: verify the packaged schema SQL loads via importlib.resources."""

from panorama_rag import db


def test_schema_sql_loads_and_defines_all_tables():
    sql = db._schema_sql()
    for table in ("tg_chats", "tg_senders", "tg_messages", "tg_sync_state"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "PRIMARY KEY (chat_id, message_id)" in sql
