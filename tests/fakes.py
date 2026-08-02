from types import SimpleNamespace


def make_message(**overrides):
    """A stand-in for telethon.tl.custom.message.Message.

    Defaults represent a plain text message with no media, reply, or forward.
    Media helper properties default to None so transform's media detection works.
    """
    base = dict(
        id=1,
        chat_id=-100,
        sender_id=7,
        date=None,
        edit_date=None,
        message="hello",
        reply_to_msg_id=None,
        fwd_from=None,
        action=None,
        sender=None,
        # media helper properties
        photo=None,
        document=None,
        voice=None,
        video=None,
        video_note=None,
        audio=None,
        gif=None,
        sticker=None,
        contact=None,
        geo=None,
        poll=None,
        web_preview=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def make_user(**overrides):
    base = dict(id=7, username="bob", first_name="Bob", last_name=None, bot=False)
    base.update(overrides)
    return SimpleNamespace(**base)


def make_dialog(**overrides):
    base = dict(
        id=-100,
        name="My Group",
        is_user=False,
        is_group=True,
        is_channel=False,
        entity=SimpleNamespace(username="mygroup", participants_count=12),
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class FakeClient:
    """Mimics the subset of telegram_client used by ingest.

    `messages_by_chat` maps chat_id -> list of fake messages ordered NEWEST first
    (matching Telethon's default iteration order).
    """

    def __init__(self, dialogs=None, messages_by_chat=None):
        self._dialogs = dialogs or []
        self._messages = messages_by_chat or {}
        self.iter_calls = []  # records (chat_id, offset_id, min_id)

    async def iter_dialogs(self):
        for d in self._dialogs:
            yield d

    async def iter_messages(self, chat_id, offset_id=0, min_id=0):
        self.iter_calls.append((chat_id, offset_id, min_id))
        for m in self._messages.get(chat_id, []):
            if offset_id and m.id >= offset_id:
                continue  # older-than-offset only (newest->oldest paging)
            if min_id and m.id <= min_id:
                continue  # strictly newer than min_id
            yield m

    def entity_for(self, chat_id):
        return chat_id  # ingest passes this straight back into iter_messages


class FakeDb:
    """In-memory stand-in for the db module's functions."""

    def __init__(self):
        self.chats = {}
        self.senders = {}
        self.messages = {}  # (chat_id, message_id) -> Message
        self.sync_state = {}  # chat_id -> SyncState-like

    async def upsert_chats(self, chats):
        for c in chats:
            self.chats[c.id] = c

    async def upsert_senders(self, senders):
        for s in senders:
            self.senders[s.id] = s

    async def upsert_messages(self, messages):
        for m in messages:
            self.messages[(m.chat_id, m.message_id)] = m

    async def get_sync_state(self, chat_id):
        return self.sync_state.get(chat_id)

    async def update_sync_state(self, chat_id, newest, oldest, backfill_complete):
        from panorama_rag.db import SyncState

        prev = self.sync_state.get(chat_id)
        prev_newest = prev.newest_message_id if prev else None
        prev_oldest = prev.oldest_message_id if prev else None
        prev_done = prev.backfill_complete if prev else False
        self.sync_state[chat_id] = SyncState(
            chat_id=chat_id,
            newest_message_id=max([x for x in (prev_newest, newest) if x is not None], default=None),
            oldest_message_id=min([x for x in (prev_oldest, oldest) if x is not None], default=None),
            backfill_complete=prev_done or backfill_complete,
        )


def make_index_message(**overrides):
    """A stand-in for models.IndexMessage with plain-text defaults."""
    from datetime import datetime, timezone

    from panorama_rag.models import IndexMessage

    base = dict(
        message_id=1,
        date=datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc),
        sender_id=7,
        sender_first_name="Anton",
        sender_last_name=None,
        sender_username="anton",
        text="hello",
        media_type=None,
        is_forwarded=False,
        is_service=False,
    )
    base.update(overrides)
    return IndexMessage(**base)


def make_chat(**overrides):
    from panorama_rag.models import Chat

    base = dict(id=-100, type="group", title="Panorama Team",
                username="panorama", members_count=10)
    base.update(overrides)
    return Chat(**base)
