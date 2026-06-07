from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Chat:
    id: int
    type: str  # "user" | "group" | "supergroup" | "channel"
    title: str | None
    username: str | None
    members_count: int | None


@dataclass(frozen=True)
class Sender:
    id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    is_bot: bool


@dataclass(frozen=True)
class Message:
    chat_id: int
    message_id: int
    sender_id: int | None
    date: datetime
    edit_date: datetime | None
    text: str
    reply_to_message_id: int | None
    forward_origin: str | None
    media_type: str | None
    media_file_id: str | None
    is_service: bool
