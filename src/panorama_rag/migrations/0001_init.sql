CREATE TABLE IF NOT EXISTS tg_chats (
    id             BIGINT PRIMARY KEY,
    type           TEXT NOT NULL,
    title          TEXT,
    username       TEXT,
    members_count  INTEGER,
    first_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_synced_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS tg_senders (
    id            BIGINT PRIMARY KEY,
    username      TEXT,
    first_name    TEXT,
    last_name     TEXT,
    is_bot        BOOLEAN NOT NULL DEFAULT false,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tg_messages (
    chat_id             BIGINT NOT NULL REFERENCES tg_chats(id),
    message_id          BIGINT NOT NULL,
    sender_id           BIGINT,
    date                TIMESTAMPTZ NOT NULL,
    edit_date           TIMESTAMPTZ,
    text                TEXT NOT NULL DEFAULT '',
    reply_to_message_id BIGINT,
    forward_origin      TEXT,
    media_type          TEXT,
    media_file_id       TEXT,
    is_service          BOOLEAN NOT NULL DEFAULT false,
    ingested_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_tg_messages_chat_date ON tg_messages (chat_id, date);
CREATE INDEX IF NOT EXISTS idx_tg_messages_sender ON tg_messages (sender_id);

CREATE TABLE IF NOT EXISTS tg_sync_state (
    chat_id           BIGINT PRIMARY KEY REFERENCES tg_chats(id),
    newest_message_id BIGINT,
    oldest_message_id BIGINT,
    backfill_complete BOOLEAN NOT NULL DEFAULT false,
    last_synced_at    TIMESTAMPTZ
);
