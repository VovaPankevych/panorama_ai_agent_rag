import os
from datetime import datetime, timezone

import asyncpg
import pytest

from panorama_rag import db
from panorama_rag.models import Chat, Message, Sender

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")


@pytest.fixture
async def conn():
    c = await asyncpg.connect(DSN)
    await db.apply_schema(c)
    await c.execute("DELETE FROM tg_messages; DELETE FROM tg_sync_state; "
                    "DELETE FROM tg_senders; DELETE FROM tg_chats;")
    yield c
    await c.close()


async def test_fetch_index_messages_joins_sender_and_orders_by_date(conn):
    await db.upsert_chats(conn, [Chat(id=-100, type="group", title="G",
                                      username=None, members_count=3)])
    await db.upsert_senders(conn, [Sender(id=7, username="anton", first_name="Anton",
                                          last_name="K", is_bot=False)])
    t0 = datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 7, 14, 18, 5, tzinfo=timezone.utc)
    await db.upsert_messages(conn, [
        Message(chat_id=-100, message_id=2, sender_id=7, date=t1, edit_date=None,
                text="second", reply_to_message_id=None, forward_origin=None,
                media_type=None, media_file_id=None, is_service=False),
        Message(chat_id=-100, message_id=1, sender_id=7, date=t0, edit_date=None,
                text="first", reply_to_message_id=None, forward_origin="<forwarded>",
                media_type="photo", media_file_id="1", is_service=False),
    ])

    rows = await db.fetch_index_messages(conn, -100)

    assert [r.message_id for r in rows] == [1, 2]
    assert rows[0].sender_first_name == "Anton"
    assert rows[0].sender_last_name == "K"
    assert rows[0].sender_username == "anton"
    assert rows[0].media_type == "photo"
    assert rows[0].is_forwarded is True
    assert rows[1].is_forwarded is False


async def test_fetch_index_messages_tolerates_missing_sender(conn):
    await db.upsert_chats(conn, [Chat(id=-100, type="group", title="G",
                                      username=None, members_count=3)])
    await db.upsert_messages(conn, [
        Message(chat_id=-100, message_id=1, sender_id=None,
                date=datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc), edit_date=None,
                text="anon", reply_to_message_id=None, forward_origin=None,
                media_type=None, media_file_id=None, is_service=False),
    ])
    rows = await db.fetch_index_messages(conn, -100)
    assert rows[0].sender_id is None
    assert rows[0].sender_first_name is None
    assert rows[0].text == "anon"


async def test_fetch_index_messages_scopes_to_one_chat(conn):
    await db.upsert_chats(conn, [
        Chat(id=-100, type="group", title="G", username=None, members_count=3),
        Chat(id=-200, type="group", title="H", username=None, members_count=3),
    ])
    t = datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc)
    await db.upsert_messages(conn, [
        Message(chat_id=-100, message_id=1, sender_id=None, date=t, edit_date=None,
                text="mine", reply_to_message_id=None, forward_origin=None,
                media_type=None, media_file_id=None, is_service=False),
        Message(chat_id=-200, message_id=1, sender_id=None, date=t, edit_date=None,
                text="theirs", reply_to_message_id=None, forward_origin=None,
                media_type=None, media_file_id=None, is_service=False),
    ])
    rows = await db.fetch_index_messages(conn, -100)
    assert [r.text for r in rows] == ["mine"]


async def test_fetch_index_chats(conn):
    await db.upsert_chats(conn, [Chat(id=-100, type="group", title="G",
                                      username="g", members_count=3)])
    chats = await db.fetch_index_chats(conn)
    assert [c.id for c in chats] == [-100]
    assert chats[0].type == "group"
    assert chats[0].username == "g"
