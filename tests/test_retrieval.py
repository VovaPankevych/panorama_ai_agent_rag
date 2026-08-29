from datetime import datetime, timezone

from panorama_rag import retrieval
from tests.fakes import FakeStore

AUG_01 = int(datetime(2026, 8, 1, tzinfo=timezone.utc).timestamp())
AUG_16 = int(datetime(2026, 8, 16, tzinfo=timezone.utc).timestamp())


def md(chat_id=-100, ts=AUG_01, title="Panorama Team"):
    return {"chat_id": chat_id, "date_start_ts": ts, "chat_title": title,
            "date_start": "2026-08-01T10:00:00+00:00",
            "date_end": "2026-08-01T10:30:00+00:00", "senders": "Anton, Vlad"}


# --- to_timestamp ---

def test_to_timestamp_parses_a_bare_date_as_utc():
    assert retrieval.to_timestamp("2026-08-01") == AUG_01


def test_to_timestamp_accepts_a_full_datetime():
    assert retrieval.to_timestamp("2026-08-01T00:00:00+00:00") == AUG_01


def test_to_timestamp_ignores_empty_and_unparseable_values():
    assert retrieval.to_timestamp(None) is None
    assert retrieval.to_timestamp("") is None
    assert retrieval.to_timestamp("last tuesday") is None  # model wrote prose, not a date


# --- build_filter ---

def test_build_filter_is_none_when_unconstrained():
    assert retrieval.build_filter() is None


def test_build_filter_single_clause_is_not_wrapped():
    assert retrieval.build_filter(chat_id=-100) == {"chat_id": -100}


def test_build_filter_date_bounds_use_gte_and_lte():
    assert retrieval.build_filter(after="2026-08-01") == {"date_start_ts": {"$gte": AUG_01}}
    assert retrieval.build_filter(before="2026-08-16") == {"date_start_ts": {"$lte": AUG_16}}


def test_build_filter_combines_clauses_with_and():
    where = retrieval.build_filter(chat_id=-100, after="2026-08-01", before="2026-08-16")
    assert where == {"$and": [
        {"chat_id": -100},
        {"date_start_ts": {"$gte": AUG_01}},
        {"date_start_ts": {"$lte": AUG_16}},
    ]}


# --- search ---

async def test_search_drops_hits_below_the_relevance_floor():
    store = FakeStore(hits=[
        ("-100:1:3", "kept", md(), 0.40),
        ("-100:4:6", "dropped", md(), 0.05),
    ])
    hits = await retrieval.search(store, "q", k=8, min_relevance=0.2)
    assert [h.text for h in hits] == ["kept"]


async def test_search_keeps_a_hit_exactly_at_the_floor():
    store = FakeStore(hits=[("-100:1:3", "boundary", md(), 0.2)])
    assert len(await retrieval.search(store, "q", k=8, min_relevance=0.2)) == 1


async def test_search_lifts_the_chunk_id_off_the_document():
    """Chroma returns the id on the Document, not inside metadata."""
    store = FakeStore(hits=[("-100:1:3", "text", md(), 0.5)])
    hits = await retrieval.search(store, "q", k=8, min_relevance=0.0)
    assert hits[0].id == "-100:1:3"


async def test_search_applies_the_chat_filter():
    store = FakeStore(hits=[
        ("-100:1:3", "wanted", md(chat_id=-100), 0.5),
        ("-200:1:3", "other chat", md(chat_id=-200), 0.9),
    ])
    hits = await retrieval.search(store, "q", k=8, min_relevance=0.0, chat_id=-100)
    assert [h.text for h in hits] == ["wanted"]


async def test_search_applies_date_bounds():
    store = FakeStore(hits=[
        ("-100:1:3", "too old", md(ts=AUG_01 - 86400), 0.9),
        ("-100:4:6", "in range", md(ts=AUG_01 + 3600), 0.5),
    ])
    hits = await retrieval.search(store, "q", k=8, min_relevance=0.0, after="2026-08-01")
    assert [h.text for h in hits] == ["in range"]


async def test_search_does_not_leak_chunk_text_through_a_warning():
    """langchain_core's out-of-range warning renders every Document into its
    message. Left unsuppressed it prints private conversations to stderr."""
    import warnings

    store = FakeStore(hits=[("-100:1:3", "PRIVATE CONVERSATION TEXT", md(), -0.29)])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await retrieval.search(store, "unrelated query", k=8, min_relevance=0.0)
    assert not [w for w in caught if "PRIVATE CONVERSATION TEXT" in str(w.message)]


async def test_search_still_surfaces_unrelated_warnings():
    """The suppression is by message, not a blanket silence."""
    import warnings

    class NoisyStore(FakeStore):
        async def asimilarity_search_with_relevance_scores(self, query, k=4, filter=None):
            warnings.warn("something else entirely", UserWarning, stacklevel=2)
            return []

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await retrieval.search(NoisyStore(), "q", k=8, min_relevance=0.0)
    assert any("something else entirely" in str(w.message) for w in caught)


# --- format_hits ---

def test_format_hits_returns_the_sentinel_when_nothing_survives():
    assert retrieval.format_hits([]) == retrieval.NO_RELEVANT_HISTORY


async def test_format_hits_includes_every_field_a_citation_needs():
    store = FakeStore(hits=[("-100:1:3", "the conversation text", md(), 0.42)])
    rendered = retrieval.format_hits(await retrieval.search(store, "q", k=8, min_relevance=0.0))
    for expected in ["chunk_id=-100:1:3", "relevance=0.420", "chat_title=Panorama Team",
                     "chat_id=-100", "senders=Anton, Vlad", "the conversation text"]:
        assert expected in rendered
