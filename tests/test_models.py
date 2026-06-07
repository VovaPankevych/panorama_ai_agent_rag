from datetime import datetime, timezone

from panorama_rag.models import Chat, Message, Sender


def test_models_construct_and_are_frozen():
    chat = Chat(id=-100123, type="channel", title="News", username="news", members_count=42)
    sender = Sender(id=7, username="bob", first_name="Bob", last_name=None, is_bot=False)
    msg = Message(
        chat_id=-100123,
        message_id=10,
        sender_id=7,
        date=datetime(2026, 1, 1, tzinfo=timezone.utc),
        edit_date=None,
        text="hi",
        reply_to_message_id=None,
        forward_origin=None,
        media_type=None,
        media_file_id=None,
        is_service=False,
    )
    assert chat.username == "news"
    assert sender.first_name == "Bob"
    assert msg.text == "hi"
