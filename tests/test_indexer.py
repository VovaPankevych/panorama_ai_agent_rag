from datetime import timedelta

from panorama_rag import indexer
from panorama_rag.chunking import ChunkParams
from tests.fakes import FakeReader, FakeStore, make_chat, make_index_message
from tests.test_chunking import DT

PARAMS = ChunkParams(target_tokens=384, overlap_tokens=76, hard_gap_seconds=21600)


def msgs(n, text="hello there friend"):
    return [
        make_index_message(message_id=i + 1, date=DT + timedelta(seconds=i * 60),
                           text=text)
        for i in range(n)
    ]


def setup(n=3, text="hello there friend", fail_for=()):
    chat = make_chat(id=-100)
    reader = FakeReader(chats=[chat], messages_by_chat={-100: msgs(n, text)},
                        fail_for=fail_for)
    return chat, reader, FakeStore()


async def run(reader, store, **kw):
    kw.setdefault("include", set())
    kw.setdefault("exclude", set())
    return await indexer.run_index(reader, store, PARAMS, batch_size=100, **kw)


async def test_first_run_upserts_everything():
    _chat, reader, store = setup()
    stats = await run(reader, store)
    assert stats.upserted == 1
    assert stats.skipped == 0
    assert stats.deleted == 0
    assert len(store.docs) == 1


async def test_second_run_embeds_nothing():
    _chat, reader, store = setup()
    await run(reader, store)
    store.calls.clear()
    stats = await run(reader, store)
    assert stats.upserted == 0
    assert stats.skipped == 1
    assert store.calls == []  # zero embed calls


async def test_changed_text_is_re_embedded():
    _chat, reader, store = setup(text="hello there friend")
    await run(reader, store)
    _chat2, reader2, _ = setup(text="completely different words now")
    stats = await run(reader2, store)
    assert stats.upserted == 1


async def test_stale_chunks_are_deleted_after_upsert():
    _chat, reader, store = setup()
    store.docs["-100:99:99"] = ("old", {"chat_id": -100, "content_hash": "stale"})
    stats = await run(reader, store)
    assert stats.deleted == 1
    assert "-100:99:99" not in store.docs
    kinds = [kind for kind, _ in store.calls]
    assert kinds.index("add") < kinds.index("delete")


async def test_dry_run_makes_no_writes():
    _chat, reader, store = setup()
    stats = await run(reader, store, dry_run=True)
    assert stats.chunks == 1
    assert store.calls == []
    assert store.docs == {}


async def test_dry_run_works_without_a_store():
    _chat, reader, _store = setup()
    stats = await run(reader, None, dry_run=True)
    assert stats.chunks == 1


async def test_dry_run_invokes_the_sampler():
    _chat, reader, store = setup()
    seen = []
    await run(reader, store, dry_run=True,
              on_sample=lambda chat, chunks: seen.append((chat.id, len(chunks))))
    assert seen == [(-100, 1)]


async def test_rebuild_re_embeds_unchanged_chunks():
    _chat, reader, store = setup()
    await run(reader, store)
    stats = await run(reader, store, rebuild=True)
    assert stats.upserted == 1
    assert stats.skipped == 0


async def test_failing_chat_does_not_abort_the_run():
    good = make_chat(id=-100)
    bad = make_chat(id=-200, title="Bad", username=None)
    reader = FakeReader(chats=[bad, good],
                        messages_by_chat={-100: msgs(3), -200: msgs(3)},
                        fail_for={-200})
    store = FakeStore()
    stats = await run(reader, store)
    assert stats.upserted == 1  # the good chat still indexed


async def test_chat_with_no_messages_is_skipped():
    chat = make_chat(id=-100)
    reader = FakeReader(chats=[chat], messages_by_chat={})
    stats = await run(reader, FakeStore())
    assert stats.chunks == 0


async def test_only_filter_restricts_to_one_chat():
    a = make_chat(id=-100, username=None)
    b = make_chat(id=-200, title="Other", username=None)
    reader = FakeReader(chats=[a, b],
                        messages_by_chat={-100: msgs(3), -200: msgs(3)})
    store = FakeStore()
    stats = await run(reader, store, only="-200")
    assert stats.chunks == 1
    assert all(md["chat_id"] == -200 for _t, md in store.docs.values())


async def test_exclude_filter_skips_a_chat():
    a = make_chat(id=-100, username=None)
    b = make_chat(id=-200, title="Other", username=None)
    reader = FakeReader(chats=[a, b],
                        messages_by_chat={-100: msgs(3), -200: msgs(3)})
    store = FakeStore()
    stats = await run(reader, store, exclude={"-200"})
    assert stats.chunks == 1
    assert all(md["chat_id"] == -100 for _t, md in store.docs.values())


# --- chat_allowed ---

def test_chat_allowed_matches_by_username():
    chat = make_chat(id=-100, username="panorama")
    assert indexer.chat_allowed(chat, {"@panorama"}, set()) is True
    assert indexer.chat_allowed(chat, {"panorama"}, set()) is True
    assert indexer.chat_allowed(chat, set(), {"@panorama"}) is False


def test_chat_allowed_defaults_to_everything():
    assert indexer.chat_allowed(make_chat(), set(), set()) is True


# --- IndexStats ---

def test_index_stats_add():
    total = indexer.IndexStats(1, 2, 3, 4) + indexer.IndexStats(10, 20, 30, 40)
    assert total == indexer.IndexStats(11, 22, 33, 44)
