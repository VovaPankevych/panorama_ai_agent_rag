"""Postgres edge: schema application, batched idempotent upserts, sync state."""

from dataclasses import dataclass
from importlib import resources

import asyncpg

from .models import Chat, IndexMessage, Message, Sender


@dataclass(frozen=True)
class SyncState:
    chat_id: int
    newest_message_id: int | None
    oldest_message_id: int | None
    backfill_complete: bool


async def connect(dsn: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(dsn, min_size=1, max_size=4)


def _schema_sql() -> str:
    return resources.files("panorama_rag.migrations").joinpath("0001_init.sql").read_text()


async def apply_schema(conn: asyncpg.Connection) -> None:
    await conn.execute(_schema_sql())


async def upsert_chats(conn: asyncpg.Connection, chats: list[Chat]) -> None:
    if not chats:
        return
    await conn.executemany(
        """
        INSERT INTO tg_chats (id, type, title, username, members_count, last_synced_at)
        VALUES ($1, $2, $3, $4, $5, now())
        ON CONFLICT (id) DO UPDATE SET
            type = EXCLUDED.type,
            title = EXCLUDED.title,
            username = EXCLUDED.username,
            members_count = EXCLUDED.members_count,
            last_synced_at = now()
        """,
        [(c.id, c.type, c.title, c.username, c.members_count) for c in chats],
    )


async def upsert_senders(conn: asyncpg.Connection, senders: list[Sender]) -> None:
    if not senders:
        return
    await conn.executemany(
        """
        INSERT INTO tg_senders (id, username, first_name, last_name, is_bot)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (id) DO UPDATE SET
            username = EXCLUDED.username,
            first_name = EXCLUDED.first_name,
            last_name = EXCLUDED.last_name,
            is_bot = EXCLUDED.is_bot
        """,
        [(s.id, s.username, s.first_name, s.last_name, s.is_bot) for s in senders],
    )


async def upsert_messages(conn: asyncpg.Connection, messages: list[Message]) -> None:
    if not messages:
        return
    await conn.executemany(
        """
        INSERT INTO tg_messages (
            chat_id, message_id, sender_id, date, edit_date, text,
            reply_to_message_id, forward_origin, media_type, media_file_id, is_service
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        ON CONFLICT (chat_id, message_id) DO UPDATE SET
            text = EXCLUDED.text,
            edit_date = EXCLUDED.edit_date,
            media_type = EXCLUDED.media_type,
            media_file_id = EXCLUDED.media_file_id
        """,
        [
            (
                m.chat_id, m.message_id, m.sender_id, m.date, m.edit_date, m.text,
                m.reply_to_message_id, m.forward_origin, m.media_type,
                m.media_file_id, m.is_service,
            )
            for m in messages
        ],
    )


async def update_sync_state(
    conn: asyncpg.Connection,
    chat_id: int,
    newest: int | None,
    oldest: int | None,
    backfill_complete: bool,
) -> None:
    await conn.execute(
        """
        INSERT INTO tg_sync_state (chat_id, newest_message_id, oldest_message_id,
                                   backfill_complete, last_synced_at)
        VALUES ($1, $2, $3, $4, now())
        ON CONFLICT (chat_id) DO UPDATE SET
            newest_message_id = GREATEST(tg_sync_state.newest_message_id, EXCLUDED.newest_message_id),
            oldest_message_id = LEAST(tg_sync_state.oldest_message_id, EXCLUDED.oldest_message_id),
            backfill_complete = tg_sync_state.backfill_complete OR EXCLUDED.backfill_complete,
            last_synced_at = now()
        """,
        chat_id, newest, oldest, backfill_complete,
    )


async def fetch_index_chats(conn: asyncpg.Connection) -> list[Chat]:
    rows = await conn.fetch(
        "SELECT id, type, title, username, members_count FROM tg_chats ORDER BY id"
    )
    return [
        Chat(id=r["id"], type=r["type"], title=r["title"],
             username=r["username"], members_count=r["members_count"])
        for r in rows
    ]


async def fetch_index_messages(conn: asyncpg.Connection, chat_id: int) -> list[IndexMessage]:
    """All of a chat's messages in chronological order, joined to sender profiles."""
    rows = await conn.fetch(
        """
        SELECT m.message_id, m.date, m.sender_id, m.text, m.media_type,
               m.forward_origin, m.is_service,
               s.first_name, s.last_name, s.username
        FROM tg_messages m
        LEFT JOIN tg_senders s ON s.id = m.sender_id
        WHERE m.chat_id = $1
        ORDER BY m.date, m.message_id
        """,
        chat_id,
    )
    return [
        IndexMessage(
            message_id=r["message_id"],
            date=r["date"],
            sender_id=r["sender_id"],
            sender_first_name=r["first_name"],
            sender_last_name=r["last_name"],
            sender_username=r["username"],
            text=r["text"] or "",
            media_type=r["media_type"],
            is_forwarded=r["forward_origin"] is not None,
            is_service=r["is_service"],
        )
        for r in rows
    ]


async def get_sync_state(conn: asyncpg.Connection, chat_id: int) -> SyncState | None:
    row = await conn.fetchrow(
        "SELECT chat_id, newest_message_id, oldest_message_id, backfill_complete "
        "FROM tg_sync_state WHERE chat_id = $1",
        chat_id,
    )
    if row is None:
        return None
    return SyncState(
        chat_id=row["chat_id"],
        newest_message_id=row["newest_message_id"],
        oldest_message_id=row["oldest_message_id"],
        backfill_complete=row["backfill_complete"],
    )
