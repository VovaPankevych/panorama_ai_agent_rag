import os
from datetime import datetime, timezone

import pytest

from panorama_rag import db
from panorama_rag.models import Chat, Message, Sender

TEST_DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DSN, reason="set TEST_DATABASE_URL to run database tests"
)


@pytest.fixture
async def pool():
    p = await db.connect(TEST_DSN)
    async with p.acquire() as conn:
        # Clean slate for a deterministic test run.
        await conn.execute(
            "DROP TABLE IF EXISTS tg_sync_state, tg_messages, tg_senders, tg_chats CASCADE"
        )
        await db.apply_schema(conn)
    yield p
    await p.close()


def _msg(message_id, text="hi", edit_date=None):
    return Message(
        chat_id=-100, message_id=message_id, sender_id=7,
        date=datetime(2026, 1, 1, tzinfo=timezone.utc), edit_date=edit_date,
        text=text, reply_to_message_id=None, forward_origin=None,
        media_type=None, media_file_id=None, is_service=False,
    )


async def test_upsert_messages_is_idempotent(pool):
    async with pool.acquire() as conn:
        await db.upsert_chats(conn, [Chat(-100, "group", "G", None, None)])
        await db.upsert_messages(conn, [_msg(1), _msg(2)])
        await db.upsert_messages(conn, [_msg(1), _msg(2)])  # second time: no dupes
        count = await conn.fetchval("SELECT count(*) FROM tg_messages")
    assert count == 2


async def test_upsert_message_updates_edit(pool):
    edited = datetime(2026, 2, 2, tzinfo=timezone.utc)
    async with pool.acquire() as conn:
        await db.upsert_chats(conn, [Chat(-100, "group", "G", None, None)])
        await db.upsert_messages(conn, [_msg(1, text="original")])
        await db.upsert_messages(conn, [_msg(1, text="edited", edit_date=edited)])
        row = await conn.fetchrow("SELECT text, edit_date FROM tg_messages WHERE message_id=1")
    assert row["text"] == "edited"
    assert row["edit_date"] == edited


async def test_sync_state_merges_monotonically(pool):
    async with pool.acquire() as conn:
        await db.upsert_chats(conn, [Chat(-100, "group", "G", None, None)])
        await db.update_sync_state(conn, -100, newest=50, oldest=10, backfill_complete=False)
        await db.update_sync_state(conn, -100, newest=40, oldest=5, backfill_complete=True)
        state = await db.get_sync_state(conn, -100)
    assert state.newest_message_id == 50   # GREATEST kept the higher newest
    assert state.oldest_message_id == 5    # LEAST kept the lower oldest
    assert state.backfill_complete is True


async def test_upsert_senders_is_idempotent(pool):
    async with pool.acquire() as conn:
        await db.upsert_senders(conn, [Sender(7, "bob", "Bob", None, False)])
        await db.upsert_senders(conn, [Sender(7, "bob2", "Bob", None, False)])
        row = await conn.fetchrow("SELECT username FROM tg_senders WHERE id=7")
    assert row["username"] == "bob2"
