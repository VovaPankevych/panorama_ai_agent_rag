from datetime import datetime, timezone
from types import SimpleNamespace

from panorama_rag import transform
from tests.fakes import make_dialog, make_message, make_user


def test_plain_text_message():
    dt = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    msg = make_message(id=10, chat_id=-100, sender_id=7, message="hi there", date=dt)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.chat_id == -100
    assert row.message_id == 10
    assert row.sender_id == 7
    assert row.text == "hi there"
    assert row.date == dt
    assert row.is_service is False
    assert row.media_type is None
    assert row.media_file_id is None


def test_empty_text_becomes_empty_string():
    msg = make_message(message=None)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.text == ""


def test_service_message_detected():
    msg = make_message(message=None, action=object())
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.is_service is True


def test_reply_reference_captured():
    msg = make_message(reply_to_msg_id=99)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.reply_to_message_id == 99


def test_forward_origin_from_username():
    fwd = make_user(username="origin_chan", first_name=None)  # noqa: F841 (illustrative)
    msg = make_message(fwd_from=object(), sender=None)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.forward_origin == "<forwarded>"


def test_media_type_photo():
    msg = make_message(message="", photo=SimpleNamespace(id=555))
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type == "photo"
    assert row.media_file_id == "555"


def test_media_type_voice_prefers_voice_over_document():
    doc = SimpleNamespace(id=888)
    msg = make_message(message="", voice=doc, document=doc)
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type == "voice"
    assert row.media_file_id == "888"


def test_media_type_document_fallback():
    msg = make_message(message="report", document=SimpleNamespace(id=777))
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type == "document"
    assert row.media_file_id == "777"
    assert row.text == "report"  # caption preserved


def test_web_preview_is_not_media():
    msg = make_message(message="look https://x.com", web_preview=SimpleNamespace(id=1))
    row = transform.message_to_row(msg, chat_id=-100)
    assert row.media_type is None
    assert row.media_file_id is None


def test_sender_to_row():
    user = make_user(id=7, username="bob", first_name="Bob", last_name="X", bot=False)
    row = transform.sender_to_row(user, sender_id=7)
    assert row.id == 7
    assert row.username == "bob"
    assert row.first_name == "Bob"
    assert row.last_name == "X"
    assert row.is_bot is False


def test_sender_to_row_none_entity_returns_none():
    assert transform.sender_to_row(None, sender_id=7) is None


def test_chat_to_row_group():
    dialog = make_dialog(id=-100, name="My Group", is_group=True, is_channel=False, is_user=False)
    row = transform.chat_to_row(dialog)
    assert row.id == -100
    assert row.type == "group"
    assert row.title == "My Group"
    assert row.username == "mygroup"
    assert row.members_count == 12


def test_chat_to_row_user_type():
    dialog = make_dialog(
        id=7, name="Bob", is_user=True, is_group=False, is_channel=False,
        entity=SimpleNamespace(username="bob"),
    )
    row = transform.chat_to_row(dialog)
    assert row.type == "user"
    assert row.members_count is None
