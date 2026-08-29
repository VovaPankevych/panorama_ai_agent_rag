import pytest

from panorama_rag import retrieval
from panorama_rag.agent_tools import build_tools, resolve_chat
from tests.fakes import FakeStore, make_chat
from tests.test_retrieval import md

CHATS = [
    make_chat(id=-100, title="Panorama Studio Team", username="panorama"),
    make_chat(id=-200, title="HypeStep Магазин взуття", username=None),
    make_chat(id=777, title=None, username="alerts"),
]


# --- resolve_chat ---

def test_resolve_chat_matches_an_exact_title():
    assert resolve_chat("Panorama Studio Team", CHATS) == -100


def test_resolve_chat_is_case_insensitive():
    assert resolve_chat("panorama studio team", CHATS) == -100


def test_resolve_chat_matches_a_username_with_or_without_at():
    assert resolve_chat("@panorama", CHATS) == -100
    assert resolve_chat("alerts", CHATS) == 777


def test_resolve_chat_matches_a_substring():
    """The model will not reproduce 'HypeStep Магазин взуття' exactly."""
    assert resolve_chat("HypeStep", CHATS) == -200


def test_resolve_chat_accepts_a_numeric_id():
    assert resolve_chat("-100", CHATS) == -100


def test_resolve_chat_returns_none_when_unknown():
    assert resolve_chat("Nonexistent Chat", CHATS) is None
    assert resolve_chat("   ", CHATS) is None


def test_resolve_chat_prefers_an_exact_match_over_a_substring():
    chats = [make_chat(id=-1, title="Team Updates"), make_chat(id=-2, title="Team")]
    assert resolve_chat("Team", chats) == -2


# --- search_chat_history ---

def tools(store):
    return {t.name: t for t in build_tools(store, CHATS, k=8, min_relevance=0.2)}


async def test_search_tool_returns_formatted_hits():
    store = FakeStore(hits=[("-100:1:3", "we shipped it", md(), 0.5)])
    out = await tools(store)["search_chat_history"].ainvoke({"query": "shipping"})
    assert "we shipped it" in out
    assert "chunk_id=-100:1:3" in out


async def test_search_tool_returns_the_sentinel_when_nothing_clears_the_floor():
    store = FakeStore(hits=[("-100:1:3", "unrelated", md(), 0.01)])
    out = await tools(store)["search_chat_history"].ainvoke({"query": "weather"})
    assert out == retrieval.NO_RELEVANT_HISTORY


async def test_search_tool_reports_an_unknown_chat_instead_of_silently_searching_everything():
    """Silently ignoring the filter would answer from the wrong chat."""
    store = FakeStore(hits=[("-100:1:3", "text", md(), 0.9)])
    out = await tools(store)["search_chat_history"].ainvoke({"query": "q", "chat": "Nope"})
    assert "No chat matches" in out
    assert ("search", "q") not in store.calls


async def test_search_tool_scopes_to_the_named_chat():
    store = FakeStore(hits=[
        ("-100:1:3", "panorama text", md(chat_id=-100), 0.9),
        ("-200:1:3", "shoe text", md(chat_id=-200), 0.9),
    ])
    out = await tools(store)["search_chat_history"].ainvoke({"query": "q", "chat": "HypeStep"})
    assert "shoe text" in out
    assert "panorama text" not in out


# --- list_chats ---

async def test_list_chats_lists_everything_by_default():
    out = await tools(FakeStore())["list_chats"].ainvoke({})
    assert "Panorama Studio Team" in out
    assert "HypeStep Магазин взуття" in out


async def test_list_chats_filters_by_substring():
    out = await tools(FakeStore())["list_chats"].ainvoke({"name_contains": "hypestep"})
    assert "HypeStep" in out
    assert "Panorama" not in out


async def test_list_chats_says_so_when_nothing_matches():
    out = await tools(FakeStore())["list_chats"].ainvoke({"name_contains": "zzz"})
    assert "No chats match" in out


@pytest.mark.parametrize("tool_name", ["search_chat_history", "list_chats"])
def test_tools_expose_a_description_for_the_model(tool_name):
    assert len(tools(FakeStore())[tool_name].description or "") > 40
