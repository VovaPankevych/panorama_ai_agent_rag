from panorama_rag.agent import append_rendered_answer
from panorama_rag.rendering import render
from panorama_rag.schemas import Citation, ConversationSummary, FactualAnswer, NoInfo


def citation():
    return Citation(chat_title="Panorama Team", chat_id=-100,
                    period="2026-08-14 18:00 to 18:24", senders="Anton, Vlad",
                    chunk_id="-100:1:25")


def test_render_factual_answer_includes_answer_confidence_and_sources():
    text = render(FactualAnswer(answer="They ship on Friday.", citations=[citation()],
                                confidence="high"))
    assert "They ship on Friday." in text
    assert "Confidence: high" in text
    assert "Panorama Team" in text
    assert "-100:1:25" in text


def test_render_summary_includes_key_points_and_participants():
    text = render(ConversationSummary(
        summary="The team planned the launch.", key_points=["ship friday", "fix cart"],
        participants=["Anton", "Vlad"], period="2026-08-01 to 2026-08-16",
        citations=[citation()]))
    assert "- ship friday" in text
    assert "Anton, Vlad" in text
    assert "Period: 2026-08-01 to 2026-08-16" in text


def test_render_no_info_states_the_reason():
    text = render(NoInfo(reason="out_of_scope", message="Not about your chats."))
    assert "out_of_scope" in text
    assert "Not about your chats." in text


def test_render_omits_the_sources_block_when_there_is_nothing_to_cite():
    text = render(FactualAnswer(answer="x", citations=[], confidence="low"))
    assert "Sources:" not in text


# --- the after_agent hook: what makes any chat UI show an answer at all ---

def test_hook_appends_the_rendered_answer_as_a_message():
    """ToolStrategy leaves the answer only in structured_response; without this
    hook a chat UI renders an empty assistant bubble."""
    response = FactualAnswer(answer="They ship on Friday.", citations=[citation()],
                             confidence="high")
    update = append_rendered_answer.after_agent({"structured_response": response}, None)
    assert "They ship on Friday." in update["messages"][0].text


def test_hook_does_nothing_without_a_structured_response():
    assert append_rendered_answer.after_agent({"structured_response": None}, None) is None
    assert append_rendered_answer.after_agent({}, None) is None


def test_render_studio_data_answer_shows_records_and_source():
    from panorama_rag.schemas import StudioDataAnswer

    text = render(StudioDataAnswer(
        answer="Three bookings today.",
        records=["Booking 4821 · Soft room · 10:00-13:00 · Ivan"],
        tools_used=["get_bookings"],
    ))
    assert "Three bookings today." in text
    assert "Booking 4821" in text
    assert "Panorama Studio API (get_bookings)" in text


def test_render_studio_data_answer_without_records_omits_the_block():
    from panorama_rag.schemas import StudioDataAnswer

    text = render(StudioDataAnswer(answer="No bookings.", records=[], tools_used=[]))
    assert "Records:" not in text
    assert "Source:" not in text
