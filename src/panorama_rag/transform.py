"""Pure mapping from Telethon objects to domain model rows. No I/O."""

from .models import Chat, Message, Sender

# Ordered so specialized document subtypes win over the generic "document".
# web_preview is intentionally excluded: a link preview does not make a text
# message into "media".
_MEDIA_CHECKS = (
    ("photo", "photo"),
    ("voice", "voice"),
    ("video_note", "video_note"),
    ("video", "video"),
    ("audio", "audio"),
    ("gif", "gif"),
    ("sticker", "sticker"),
    ("document", "document"),
    ("contact", "contact"),
    ("geo", "geo"),
    ("poll", "poll"),
)


def _media_type(msg) -> str | None:
    for attr, label in _MEDIA_CHECKS:
        if getattr(msg, attr, None) is not None:
            return label
    return None


def _media_file_id(msg) -> str | None:
    photo = getattr(msg, "photo", None)
    if photo is not None and getattr(photo, "id", None) is not None:
        return str(photo.id)
    document = getattr(msg, "document", None)
    if document is not None and getattr(document, "id", None) is not None:
        return str(document.id)
    return None


def _forward_origin(msg) -> str | None:
    return "<forwarded>" if getattr(msg, "fwd_from", None) is not None else None


def _dialog_type(dialog) -> str:
    if getattr(dialog, "is_user", False):
        return "user"
    if getattr(dialog, "is_channel", False):
        # Telethon flags megagroups as both group and channel; treat broadcast
        # channels as "channel", supergroups as "supergroup".
        return "supergroup" if getattr(dialog, "is_group", False) else "channel"
    return "group"


def message_to_row(msg, chat_id: int) -> Message:
    return Message(
        chat_id=chat_id,
        message_id=msg.id,
        sender_id=getattr(msg, "sender_id", None),
        date=msg.date,
        edit_date=getattr(msg, "edit_date", None),
        text=getattr(msg, "message", None) or "",
        reply_to_message_id=getattr(msg, "reply_to_msg_id", None),
        forward_origin=_forward_origin(msg),
        media_type=_media_type(msg),
        media_file_id=_media_file_id(msg),
        is_service=getattr(msg, "action", None) is not None,
    )


def sender_to_row(entity, sender_id: int | None) -> Sender | None:
    if entity is None or sender_id is None:
        return None
    return Sender(
        id=sender_id,
        username=getattr(entity, "username", None),
        first_name=getattr(entity, "first_name", None),
        last_name=getattr(entity, "last_name", None),
        is_bot=bool(getattr(entity, "bot", False)),
    )


def chat_to_row(dialog) -> Chat:
    entity = getattr(dialog, "entity", None)
    return Chat(
        id=dialog.id,
        type=_dialog_type(dialog),
        title=getattr(dialog, "name", None),
        username=getattr(entity, "username", None),
        members_count=getattr(entity, "participants_count", None),
    )
