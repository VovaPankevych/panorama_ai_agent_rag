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
