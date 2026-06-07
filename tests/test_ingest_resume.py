from panorama_rag import ingest
from panorama_rag.db import SyncState
from tests.fakes import FakeClient, FakeDb, make_dialog, make_message


def test_backfill_offset_id_none_state_is_zero():
    assert ingest.backfill_offset_id(None) == 0


def test_backfill_offset_id_resumes_from_oldest():
    state = SyncState(chat_id=-100, newest_message_id=50, oldest_message_id=10, backfill_complete=False)
    assert ingest.backfill_offset_id(state) == 10


def test_sync_min_id_none_state_is_zero():
    assert ingest.sync_min_id(None) == 0


def test_sync_min_id_uses_newest():
    state = SyncState(chat_id=-100, newest_message_id=50, oldest_message_id=10, backfill_complete=False)
    assert ingest.sync_min_id(state) == 50


def _dialog(chat_id):
    return make_dialog(id=chat_id, name=f"chat{chat_id}", is_group=True, is_channel=False, is_user=False)


async def test_backfill_ingests_all_and_marks_complete():
    msgs = [make_message(id=i, chat_id=-100, sender_id=7, message=f"m{i}") for i in (3, 2, 1)]
    client = FakeClient(dialogs=[_dialog(-100)], messages_by_chat={-100: msgs})
    db = FakeDb()

    await ingest.run_backfill(client, db, batch_size=2)

    assert len(db.messages) == 3
    assert db.sync_state[-100].backfill_complete is True
    assert db.sync_state[-100].newest_message_id == 3
    assert db.sync_state[-100].oldest_message_id == 1


async def test_backfill_skips_already_complete_chats():
    client = FakeClient(dialogs=[_dialog(-100)], messages_by_chat={-100: [make_message(id=1)]})
    db = FakeDb()
    db.sync_state[-100] = SyncState(-100, newest_message_id=1, oldest_message_id=1, backfill_complete=True)

    await ingest.run_backfill(client, db, batch_size=10)

    assert client.iter_calls == []  # no message iteration happened for a completed chat


async def test_sync_fetches_only_newer_messages():
    # Stored newest is 2; only message id 3 is newer and should be ingested.
    all_msgs = [make_message(id=i, chat_id=-100, message=f"m{i}") for i in (3, 2, 1)]
    client = FakeClient(dialogs=[_dialog(-100)], messages_by_chat={-100: all_msgs})
    db = FakeDb()
    db.chats[-100] = None
    db.sync_state[-100] = SyncState(-100, newest_message_id=2, oldest_message_id=1, backfill_complete=True)

    await ingest.run_sync(client, db, batch_size=10)

    assert set(k[1] for k in db.messages) == {3}
    assert db.sync_state[-100].newest_message_id == 3


async def test_failing_chat_does_not_abort_run():
    class Boom(FakeClient):
        async def iter_messages(self, chat_id, offset_id=0, min_id=0):
            if chat_id == -100:
                raise RuntimeError("restricted channel")
            for m in self._messages.get(chat_id, []):
                yield m

    client = Boom(
        dialogs=[_dialog(-100), _dialog(-200)],
        messages_by_chat={-200: [make_message(id=9, chat_id=-200)]},
    )
    db = FakeDb()

    await ingest.run_backfill(client, db, batch_size=10)  # must not raise

    assert (-200, 9) in db.messages  # the healthy chat still got ingested


def test_filter_includes_only_listed_chats():
    assert ingest.dialog_allowed(_dialog(-100), include={"-100"}, exclude=set()) is True
    assert ingest.dialog_allowed(_dialog(-200), include={"-100"}, exclude=set()) is False


def test_filter_excludes_listed_chats():
    assert ingest.dialog_allowed(_dialog(-100), include=set(), exclude={"-100"}) is False


def test_filter_matches_username():
    # _dialog uses make_dialog's default entity (username="mygroup")
    assert ingest.dialog_allowed(_dialog(-100), include={"@mygroup"}, exclude=set()) is True
