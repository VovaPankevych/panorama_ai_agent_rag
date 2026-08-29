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


def _matches(metadata, where):
    """Evaluate the subset of Chroma's `where` grammar that build_filter emits:
    equality, $gte/$lte, and $and."""
    if "$and" in where:
        return all(_matches(metadata, clause) for clause in where["$and"])
    for key, condition in where.items():
        value = metadata.get(key)
        if isinstance(condition, dict):
            if "$gte" in condition and not (value is not None and value >= condition["$gte"]):
                return False
            if "$lte" in condition and not (value is not None and value <= condition["$lte"]):
                return False
        elif value != condition:
            return False
    return True


class FakeStore:
    """In-memory stand-in for langchain_chroma.Chroma.

    Records call order so tests can assert upsert-before-delete.

    `get` reproduces Chroma Cloud's Get quota: a request with no `limit` is
    silently truncated to `max_get`, and asking for more than that errors. A
    fake that returned everything hid a real truncation bug in `existing_hashes`.
    """

    def __init__(self, collection_metadata=None, max_get=300, hits=()):
        self.docs = {}  # id -> (page_content, metadata)
        self.calls = []  # ("add", n) / ("delete", n) / ("search", query)
        self.max_get = max_get
        self.hits = list(hits)  # (id, text, metadata, score) for similarity search
        self._collection = SimpleNamespace(metadata=collection_metadata)

    def get(self, where=None, include=None, limit=None, offset=None):
        if limit is not None and limit > self.max_get:
            raise RuntimeError(
                f"Quota exceeded: 'Limit value' exceeded quota limit for action "
                f"'Get': current usage of {limit} exceeds limit of {self.max_get}"
            )
        ids, metadatas = [], []
        for doc_id, (_text, md) in self.docs.items():
            if where and md.get("chat_id") != where.get("chat_id"):
                continue
            ids.append(doc_id)
            metadatas.append(md)
        start = offset or 0
        end = start + (limit or self.max_get)
        return {"ids": ids[start:end], "metadatas": metadatas[start:end]}

    def add_documents(self, documents, ids=None):
        self.calls.append(("add", len(documents)))
        for doc, doc_id in zip(documents, ids):
            self.docs[doc_id] = (doc.page_content, doc.metadata)
        return list(ids)

    async def asimilarity_search_with_relevance_scores(self, query, k=4, filter=None):
        """Seeded search. `self.hits` is a list of (id, text, metadata, score);
        results come back in seeded order, filtered and truncated to k.

        Scores are returned unfiltered, exactly as Chroma does — dropping the
        low ones is `retrieval.search`'s job, and the tests check that boundary.

        Out-of-range scores raise the same UserWarning langchain_core raises,
        because that warning renders every Document into its message and would
        spill private chat content into stderr. Modelling it here is what lets a
        test prove the suppression works.
        """
        import warnings

        from langchain_core.documents import Document

        self.calls.append(("search", query))
        out = []
        for doc_id, text, md, score in self.hits:
            if filter and not _matches(md, filter):
                continue
            out.append((Document(page_content=text, metadata=md, id=doc_id), score))
        out = out[:k]
        if any(not 0 <= score <= 1 for _, score in out):
            warnings.warn(f"Relevance scores must be between 0 and 1, got {out}",
                          UserWarning, stacklevel=2)
        return out

    def delete(self, ids=None):
        self.calls.append(("delete", len(ids)))
        for doc_id in ids:
            self.docs.pop(doc_id, None)


class FakeReader:
    """Stand-in for the Postgres read layer used by the indexer."""

    def __init__(self, chats=None, messages_by_chat=None, fail_for=()):
        self._chats = chats or []
        self._messages = messages_by_chat or {}
        self._fail_for = set(fail_for)

    async def fetch_chats(self):
        return list(self._chats)

    async def fetch_messages(self, chat_id):
        if chat_id in self._fail_for:
            raise RuntimeError(f"boom for {chat_id}")
        return list(self._messages.get(chat_id, []))
