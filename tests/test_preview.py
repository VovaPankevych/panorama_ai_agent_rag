from datetime import datetime, timezone
from types import SimpleNamespace

from panorama_rag import preview
from tests.fakes import make_message


def _dialog(cid):
    return SimpleNamespace(
        id=cid, name=f"chat{cid}", is_user=False, is_group=True, is_channel=False,
        entity=SimpleNamespace(id=cid, username=f"u{cid}", participants_count=3),
    )


class PreviewFakeClient:
    def __init__(self, dialogs, messages_by_chat):
        self._dialogs = dialogs
        self._messages = messages_by_chat

    async def iter_dialogs(self):
        for d in self._dialogs:
            yield d

    async def iter_messages(self, entity, limit=None):
        msgs = self._messages.get(entity.id, [])
        for m in msgs[: limit if limit else len(msgs)]:
            yield m


async def test_preview_respects_limits_and_prints(capsys):
    dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
    msgs = [make_message(id=i, chat_id=-100, message=f"m{i}", date=dt) for i in (3, 2, 1)]
    client = PreviewFakeClient([_dialog(-100), _dialog(-200)], {-100: msgs, -200: []})

    await preview.run_preview(client, n_chats=1, n_messages=2)

    out = capsys.readouterr().out
    assert "CHAT id=-100" in out
    assert "'m3'" in out  # newest sampled message text shown
    assert "NO data was written" in out
    assert "CHAT id=-200" not in out  # n_chats=1 limit respected


async def test_preview_only_filter(capsys):
    dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
    client = PreviewFakeClient(
        [_dialog(-100), _dialog(-200)],
        {-100: [make_message(id=1, date=dt)], -200: [make_message(id=9, date=dt)]},
    )

    await preview.run_preview(client, n_chats=5, n_messages=5, only="-200")

    out = capsys.readouterr().out
    assert "CHAT id=-200" in out
    assert "CHAT id=-100" not in out
