"""Orchestrates backfill and incremental sync between Telegram and Postgres."""

import logging

from . import transform

log = logging.getLogger("panorama_rag.ingest")


def backfill_offset_id(state) -> int:
    """Backfill pages newest->oldest; resume from the lowest id we already stored."""
    if state and state.oldest_message_id:
        return state.oldest_message_id
    return 0


def sync_min_id(state) -> int:
    """Incremental sync wants only messages newer than the newest we stored."""
    if state and state.newest_message_id:
        return state.newest_message_id
    return 0


def dialog_allowed(dialog, include: set[str], exclude: set[str]) -> bool:
    """Honor the include/exclude filter. Keys match by chat id or @username."""
    keys = {str(dialog.id)}
    username = getattr(getattr(dialog, "entity", None), "username", None)
    if username:
        keys.add("@" + username)
        keys.add(username)
    if include and keys.isdisjoint(include):
        return False
    if exclude and not keys.isdisjoint(exclude):
        return False
    return True


async def _discover_chats(client, db, include: set[str], exclude: set[str]):
    chats = []
    dialogs = []
    async for dialog in client.iter_dialogs():
        if not dialog_allowed(dialog, include, exclude):
            continue
        chats.append(transform.chat_to_row(dialog))
        dialogs.append(dialog)
    await db.upsert_chats(chats)
    return dialogs


async def _ingest_chat(client, db, chat_id, entity, *, offset_id, min_id, batch_size):
    """Iterate a single chat, upserting in batches. Returns (count, newest, oldest)."""
    batch: list = []
    senders: dict = {}
    count = 0
    newest = None
    oldest = None

    async def flush(backfill_complete):
        nonlocal batch, senders
        if batch:
            await db.upsert_senders(list(senders.values()))
            await db.upsert_messages(batch)
            await db.update_sync_state(
                chat_id, newest=newest, oldest=oldest, backfill_complete=backfill_complete
            )
            batch = []
            senders = {}

    async for msg in client.iter_messages(entity, offset_id=offset_id, min_id=min_id):
        row = transform.message_to_row(msg, chat_id)
        batch.append(row)
        count += 1
        newest = row.message_id if newest is None else max(newest, row.message_id)
        oldest = row.message_id if oldest is None else min(oldest, row.message_id)

        sender_entity = getattr(msg, "sender", None)
        sender_row = transform.sender_to_row(sender_entity, row.sender_id)
        if sender_row is not None:
            senders[sender_row.id] = sender_row

        if len(batch) >= batch_size:
            await flush(backfill_complete=False)

    await flush(backfill_complete=False)
    return count, newest, oldest


async def run_backfill(client, db, *, batch_size: int = 500,
                       include: set[str] = frozenset(), exclude: set[str] = frozenset()) -> None:
    dialogs = await _discover_chats(client, db, include, exclude)
    for i, dialog in enumerate(dialogs, start=1):
        chat_id = dialog.id
        state = await db.get_sync_state(chat_id)
        if state and state.backfill_complete:
            log.info("skip backfilled chat %s/%s id=%s", i, len(dialogs), chat_id)
            continue
        entity = client.entity_for(chat_id)
        try:
            count, newest, oldest = await _ingest_chat(
                client, db, chat_id, entity,
                offset_id=backfill_offset_id(state), min_id=0, batch_size=batch_size,
            )
            await db.update_sync_state(
                chat_id, newest=newest, oldest=oldest, backfill_complete=True
            )
            log.info("backfilled chat %s/%s id=%s msgs=%s", i, len(dialogs), chat_id, count)
        except Exception:  # one bad chat must not abort the whole run
            log.exception("backfill failed for chat id=%s, skipping", chat_id)


async def run_sync(client, db, *, batch_size: int = 500,
                   include: set[str] = frozenset(), exclude: set[str] = frozenset()) -> None:
    dialogs = await _discover_chats(client, db, include, exclude)
    for i, dialog in enumerate(dialogs, start=1):
        chat_id = dialog.id
        state = await db.get_sync_state(chat_id)
        entity = client.entity_for(chat_id)
        try:
            count, newest, oldest = await _ingest_chat(
                client, db, chat_id, entity,
                offset_id=0, min_id=sync_min_id(state), batch_size=batch_size,
            )
            log.info("synced chat %s/%s id=%s new=%s", i, len(dialogs), chat_id, count)
        except Exception:
            log.exception("sync failed for chat id=%s, skipping", chat_id)
