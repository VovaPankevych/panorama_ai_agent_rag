"""Telethon edge: build client, interactive login, dialog/message iteration."""

import asyncio
import logging

from telethon import TelegramClient
from telethon.errors import FloodWaitError, SessionPasswordNeededError
from telethon.sessions import StringSession

from .config import Settings

log = logging.getLogger("panorama_rag.telegram")


async def sleep_for_flood(err: FloodWaitError, sleeper=asyncio.sleep) -> None:
    log.warning("FloodWait: sleeping %s seconds", err.seconds)
    await sleeper(err.seconds)


def build_client(settings: Settings) -> TelegramClient:
    if not settings.tg_api_id or not settings.tg_api_hash:
        raise RuntimeError("TG_API_ID and TG_API_HASH are required (see .env.example)")
    return TelegramClient(
        StringSession(settings.tg_session or None),
        settings.tg_api_id,
        settings.tg_api_hash,
        flood_sleep_threshold=settings.flood_sleep_threshold,
        device_model=settings.device_model,
        system_version=settings.system_version,
        app_version=settings.app_version,
        lang_code=settings.lang_code,
        system_lang_code=settings.lang_code,
    )


async def start_client(client: TelegramClient, settings: Settings) -> None:
    """Connect and authorize. Uses TG_PHONE if set so login won't prompt for the phone."""
    if settings.tg_phone:
        log.info("Using stored phone ending in %s", settings.tg_phone[-4:])
        await client.start(phone=settings.tg_phone)
    else:
        await client.start()


async def login(settings: Settings) -> str:
    """Interactive login. Returns a StringSession to save into TG_SESSION."""
    client = build_client(settings)
    await start_client(client, settings)  # prompts for the code (and 2FA password) as needed
    session_str = client.session.save()
    await client.disconnect()
    return session_str


def _print_qr(url: str) -> None:
    import qrcode

    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    qr.print_ascii(invert=True)
    print("\nCan't scan it? Open this same login link from another logged-in Telegram:")
    print(url + "\n")


async def qr_login(settings: Settings) -> str:
    """Log in by QR code — no SMS/app code needed. Returns a StringSession.

    Approve it from an already-logged-in official app:
    Settings -> Devices -> Link Desktop Device, then scan the code.
    """
    client = build_client(settings)
    await client.connect()
    try:
        if await client.is_user_authorized():
            return client.session.save()
        qr = await client.qr_login()
        while True:
            _print_qr(qr.url)
            print(
                "Telegram app -> Settings -> Devices -> Link Desktop Device, "
                "then scan the QR above. Waiting (Ctrl-C to abort)..."
            )
            try:
                await qr.wait(timeout=60)
                break
            except asyncio.TimeoutError:
                await qr.recreate()  # token expires (~30-60s); regenerate and redisplay
            except SessionPasswordNeededError:
                from getpass import getpass

                password = getpass("Two-step verification password: ")
                await client.sign_in(password=password)
                break
        return client.session.save()
    finally:
        await client.disconnect()


class TelegramSource:
    """Adapts a connected TelegramClient to the interface ingest.py expects."""

    def __init__(self, client: TelegramClient):
        self._client = client

    async def iter_dialogs(self):
        async for dialog in self._client.iter_dialogs():
            yield dialog

    async def iter_messages(self, entity, offset_id=0, min_id=0):
        while True:
            try:
                async for msg in self._client.iter_messages(
                    entity, offset_id=offset_id, min_id=min_id
                ):
                    yield msg
                return
            except FloodWaitError as err:
                await sleep_for_flood(err)
                # loop retries the iteration after sleeping

    def entity_for(self, dialog_id):
        return dialog_id
