"""Dry run: fetch a small sample from Telegram and print the normalized rows.

Read-only — never connects to or writes to the database. Useful for eyeballing
exactly what `transform` produces before running a real backfill.
"""

import logging

from . import transform
from .ingest import dialog_allowed

log = logging.getLogger("panorama_rag.preview")


async def run_preview(client, *, n_chats: int = 3, n_messages: int = 5, only: str | None = None) -> None:
    include = {only} if only else set()
    shown = 0
    async for dialog in client.iter_dialogs():
        if include and not dialog_allowed(dialog, include, set()):
            continue
        chat = transform.chat_to_row(dialog)
        print(
            f"\n=== CHAT id={chat.id} type={chat.type} title={chat.title!r} "
            f"username={chat.username!r} members={chat.members_count} ==="
        )
        n = 0
        async for msg in client.iter_messages(dialog.entity, limit=n_messages):
            row = transform.message_to_row(msg, chat.id)
            sender = transform.sender_to_row(getattr(msg, "sender", None), row.sender_id)
            text = row.text if len(row.text) <= 200 else row.text[:200] + "…"
            date_str = row.date.strftime("%Y-%m-%d %H:%M") if row.date else "?"
            print(f"  [msg #{row.message_id}] {date_str} "
                  f"sender_id={row.sender_id} service={row.is_service}")
            if sender:
                who = " ".join(x for x in (sender.first_name, sender.last_name) if x) or "?"
                print(f"      sender : {who} @{sender.username or '-'} bot={sender.is_bot}")
            print(f"      text   : {text!r}")
            if row.media_type:
                print(f"      media  : {row.media_type} file_id={row.media_file_id}")
            if row.reply_to_message_id:
                print(f"      reply  : ->{row.reply_to_message_id}")
            if row.forward_origin:
                print(f"      forward: {row.forward_origin}")
            n += 1
        if n == 0:
            print("  (no messages)")
        shown += 1
        if shown >= n_chats:
            break
    print(
        f"\nDry run complete — sampled {shown} chat(s), up to {n_messages} msgs each. "
        f"NO data was written to the database."
    )
