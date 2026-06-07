from telethon.errors import FloodWaitError

from panorama_rag.telegram_client import sleep_for_flood


class _Recorder:
    def __init__(self):
        self.slept = []

    async def __call__(self, seconds):
        self.slept.append(seconds)


async def test_sleep_for_flood_sleeps_requested_seconds():
    rec = _Recorder()
    err = FloodWaitError(request=None)
    err.seconds = 7
    await sleep_for_flood(err, sleeper=rec)
    assert rec.slept == [7]
