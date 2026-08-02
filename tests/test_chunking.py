from datetime import datetime, timedelta, timezone

from panorama_rag import chunking
from panorama_rag.chunking import ChunkParams
from tests.fakes import make_chat, make_index_message

DT = datetime(2026, 7, 14, 18, 0, tzinfo=timezone.utc)
PARAMS = ChunkParams(target_tokens=384, overlap_tokens=76, hard_gap_seconds=21600)


def seq(n, *, start=DT, step_seconds=60, text="hello there friend", id_start=1, **kw):
    """n messages, `step_seconds` apart, ids id_start..id_start+n-1."""
    return [
        make_index_message(
            message_id=id_start + i, date=start + timedelta(seconds=i * step_seconds),
            text=text, **kw,
        )
        for i in range(n)
    ]


def chunk(messages, params=PARAMS):
    return chunking.chunk_chat(make_chat(), messages, params)


# --- display names ---

def test_display_name_prefers_full_name():
    m = make_index_message(sender_first_name="Anton", sender_last_name="K")
    assert chunking.display_name(m) == "Anton K"


def test_display_name_falls_back_to_username():
    m = make_index_message(sender_first_name=None, sender_last_name=None,
                           sender_username="anton")
    assert chunking.display_name(m) == "@anton"


def test_display_name_falls_back_to_user_id():
    m = make_index_message(sender_first_name=None, sender_last_name=None,
                           sender_username=None, sender_id=42)
    assert chunking.display_name(m) == "user42"


def test_display_name_unknown_when_no_sender():
    m = make_index_message(sender_first_name=None, sender_last_name=None,
                           sender_username=None, sender_id=None)
    assert chunking.display_name(m) == "unknown"


# --- rendering ---

def test_render_body_plain():
    assert chunking.render_body(make_index_message(text="hi")) == "hi"


def test_render_body_media_placeholder():
    m = make_index_message(text="", media_type="photo")
    assert chunking.render_body(m) == "[photo]"


def test_render_body_media_with_caption():
    m = make_index_message(text="look", media_type="photo")
    assert chunking.render_body(m) == "[photo] look"


def test_render_body_forwarded_prefix():
    m = make_index_message(text="news", is_forwarded=True)
    assert chunking.render_body(m) == "[fwd] news"


def test_render_line_includes_date_and_sender():
    m = make_index_message(text="hi", date=DT)
    assert chunking.render_line(m) == "[07-14 18:00] Anton: hi"


def test_render_header():
    chat = make_chat(title="Panorama Team", type="group")
    assert chunking.render_header(chat, DT) == "Chat: Panorama Team (group) · 2026-07-14"


def test_render_header_falls_back_to_id_when_title_missing():
    chat = make_chat(title=None, id=-100)
    assert chunking.render_header(chat, DT) == "Chat: -100 (group) · 2026-07-14"


# --- eligibility ---

def test_service_messages_are_not_usable():
    assert chunking.is_usable(make_index_message(is_service=True)) is False


def test_empty_message_without_media_is_not_usable():
    assert chunking.is_usable(make_index_message(text="", media_type=None)) is False


def test_empty_message_with_media_is_usable():
    assert chunking.is_usable(make_index_message(text="", media_type="photo")) is True


# --- packing ---

def test_single_message_chat_yields_one_chunk():
    chunks = chunk(seq(1))
    assert len(chunks) == 1
    assert chunks[0].metadata["n_messages"] == 1


def test_empty_chat_yields_no_chunks():
    assert chunk([]) == []


def test_all_service_messages_yields_no_chunks():
    assert chunk(seq(5, is_service=True)) == []


def test_packing_respects_target_tokens():
    chunks = chunk(seq(200))
    for c in chunks:
        body = "\n".join(c.text.split("\n")[1:])  # drop the header line
        assert chunking.count_tokens(body) <= PARAMS.target_tokens


def test_hard_gap_forces_a_break():
    msgs = seq(2) + seq(2, start=DT + timedelta(hours=12), id_start=3)
    chunks = chunk(msgs)
    assert len(chunks) == 2
    assert chunks[0].metadata["n_messages"] == 2
    assert chunks[1].metadata["n_messages"] == 2


def test_overlap_carried_across_soft_break():
    chunks = chunk(seq(200))
    assert len(chunks) > 1
    first_last_id = chunks[0].metadata["last_message_id"]
    second_first_id = chunks[1].metadata["first_message_id"]
    assert second_first_id <= first_last_id  # the tail was carried forward


def test_overlap_not_carried_across_hard_break():
    # 60 messages, then a 12h silence, then 60 more starting at id 100
    a = seq(60)
    b = seq(60, start=DT + timedelta(hours=12), id_start=100)
    chunks = chunk(a + b)
    boundary = next(i for i, c in enumerate(chunks)
                    if c.metadata["first_message_id"] >= 100)
    assert chunks[boundary].metadata["first_message_id"] == 100
    # nothing from before the gap leaked forward
    assert chunks[boundary - 1].metadata["last_message_id"] < 100


def test_oversized_single_message_is_not_split():
    big = "слово " * 2000
    chunks = chunk([make_index_message(message_id=1, text=big)])
    assert len(chunks) == 1
    assert chunks[0].metadata["n_messages"] == 1


# --- identity and metadata ---

def test_chunk_id_is_deterministic_and_derived_from_message_range():
    chunks = chunk(seq(3))
    assert chunks[0].id == "-100:1:3"


def test_chunking_is_deterministic():
    a = chunk(seq(50))
    b = chunk(seq(50))
    assert [c.id for c in a] == [c.id for c in b]
    assert [c.content_hash for c in a] == [c.content_hash for c in b]


def test_content_hash_changes_when_text_changes():
    a = chunk(seq(3, text="hello"))
    b = chunk(seq(3, text="goodbye"))
    assert a[0].content_hash != b[0].content_hash


def test_metadata_has_no_none_or_list_values():
    for c in chunk(seq(50)):
        for key, value in c.metadata.items():
            assert value is not None, key
            assert isinstance(value, (str, int, float, bool)), key


def test_metadata_fields():
    c = chunk(seq(3))[0]
    md = c.metadata
    assert md["chat_id"] == -100
    assert md["chat_type"] == "group"
    assert md["chat_title"] == "Panorama Team"
    assert md["first_message_id"] == 1
    assert md["last_message_id"] == 3
    assert md["n_messages"] == 3
    assert md["senders"] == "Anton"
    assert md["has_media"] is False
    assert md["date_start_ts"] == int(DT.timestamp())
    assert md["content_hash"] == c.content_hash


def test_metadata_chat_title_empty_string_when_null():
    chunks = chunking.chunk_chat(make_chat(title=None), seq(2), PARAMS)
    assert chunks[0].metadata["chat_title"] == ""


def test_metadata_has_media_true_when_any_message_has_media():
    msgs = seq(2) + [make_index_message(message_id=3, text="", media_type="voice",
                                        date=DT + timedelta(seconds=120))]
    assert chunk(msgs)[0].metadata["has_media"] is True


def test_metadata_senders_lists_unique_names_in_first_appearance_order():
    msgs = [
        make_index_message(message_id=1, date=DT, sender_first_name="Anton"),
        make_index_message(message_id=2, date=DT + timedelta(seconds=60),
                           sender_first_name="Vlad"),
        make_index_message(message_id=3, date=DT + timedelta(seconds=120),
                           sender_first_name="Anton"),
    ]
    assert chunk(msgs)[0].metadata["senders"] == "Anton, Vlad"


def test_header_present_in_chunk_text():
    c = chunk(seq(2))[0]
    assert c.text.startswith("Chat: Panorama Team (group) · 2026-07-14\n")
