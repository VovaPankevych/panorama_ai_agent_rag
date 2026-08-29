import pytest
from pydantic import ValidationError

from panorama_rag.schemas import (
    Citation,
    ConversationSummary,
    FactualAnswer,
    NoInfo,
)


def citation(**overrides):
    base = dict(chat_title="Panorama Team", chat_id=-100,
                period="2026-08-14 18:00 to 18:24", senders="Anton, Vlad",
                chunk_id="-100:1:25")
    base.update(overrides)
    return Citation(**base)


def test_factual_answer_validates():
    answer = FactualAnswer(answer="They agreed to ship on Friday.",
                           citations=[citation()], confidence="high")
    assert answer.citations[0].chunk_id == "-100:1:25"


def test_conversation_summary_validates():
    summary = ConversationSummary(
        summary="The team planned the launch.", key_points=["ship friday", "fix the cart"],
        participants=["Anton", "Vlad"], period="2026-08-01 to 2026-08-16",
        citations=[citation()],
    )
    assert len(summary.key_points) == 2


def test_no_info_validates_both_reasons():
    assert NoInfo(reason="out_of_scope", message="Not about your chats.").reason == "out_of_scope"
    assert NoInfo(reason="not_in_history", message="Nothing found.").reason == "not_in_history"


def test_no_info_rejects_an_invented_reason():
    """The reason is a closed set so callers can branch on it."""
    with pytest.raises(ValidationError):
        NoInfo(reason="dunno", message="...")


def test_confidence_is_a_closed_set():
    with pytest.raises(ValidationError):
        FactualAnswer(answer="x", citations=[citation()], confidence="very high")


def test_every_field_carries_a_description_for_schema_routing():
    """The model routes on these descriptions; a bare field is a silent quality loss."""
    for model in (Citation, FactualAnswer, ConversationSummary, NoInfo):
        for name, field in model.model_fields.items():
            assert field.description, f"{model.__name__}.{name} has no description"


# --- bookings side ---

def test_studio_data_answer_validates():
    from panorama_rag.schemas import StudioDataAnswer

    answer = StudioDataAnswer(
        answer="Three bookings today.",
        records=["Booking 4821 · Soft room · 2026-08-29 10:00-13:00 · Ivan · paid 4500 UAH"],
        tools_used=["get_bookings"],
    )
    assert answer.tools_used == ["get_bookings"]


def test_route_rejects_an_unknown_destination():
    from panorama_rag.schemas import Route

    Route(destination="bookings", reason="asks about halls")
    with pytest.raises(ValidationError):
        Route(destination="somewhere_else", reason="x")


def test_specialist_unions_cannot_produce_each_others_shapes():
    """The narrow unions are why routing helps: the archive agent has no way to
    emit a bookings answer, and vice versa."""
    import typing

    from panorama_rag.schemas import (
        ArchiveResponse,
        BookingResponse,
        ConversationSummary,
        FactualAnswer,
        StudioDataAnswer,
    )

    archive = typing.get_args(ArchiveResponse)
    bookings = typing.get_args(BookingResponse)
    assert StudioDataAnswer not in archive
    assert FactualAnswer not in bookings and ConversationSummary not in bookings
