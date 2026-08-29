"""The supervisor's wiring: routing, the out-of-scope short circuit, and the
degraded mode when the bookings MCP is unavailable.

The router model is stubbed — these tests pin the graph's control flow, not the
classifier's judgement, which is verified live.
"""

import pytest

from panorama_rag import supervisor
from panorama_rag.config import Settings
from panorama_rag.schemas import NoInfo, Route, StudioDataAnswer
from tests.fakes import FakeStore, make_chat

CHATS = [make_chat(id=-100, title="Panorama Studio Team")]
SETTINGS = Settings(_env_file=None, openai_api_key="sk-test")


class StubRouter:
    """Stands in for `model.with_structured_output(Route)`."""

    def __init__(self, destination, reason="stubbed"):
        self.route = Route(destination=destination, reason=reason)
        self.calls = []

    async def ainvoke(self, messages, *args, **kwargs):
        self.calls.append(messages)
        return self.route


class StubAgent:
    """Stands in for a compiled create_agent subgraph. Callable, because that is
    what LangGraph accepts as a node."""

    def __init__(self, name):
        self.name = name
        self.calls = 0

    async def __call__(self, state, *args, **kwargs):
        self.calls += 1
        response = StudioDataAnswer(answer=f"from {self.name}", records=[], tools_used=[])
        return {"structured_response": response, "messages": []}


@pytest.fixture
def wired(monkeypatch):
    """Build a supervisor whose router and subagents are stubs."""
    made = {}

    def build(destination, *, booking_tools=("tool",)):
        router = StubRouter(destination)
        archive, bookings = StubAgent("archive"), StubAgent("bookings")
        monkeypatch.setattr(supervisor, "build_model",
                            lambda *a, **k: type("M", (), {
                                "with_structured_output": lambda self, schema: router})())
        monkeypatch.setattr(supervisor, "build_archive_agent", lambda *a, **k: archive)
        monkeypatch.setattr(supervisor, "build_bookings_agent", lambda *a, **k: bookings)
        graph = supervisor.build_supervisor(
            SETTINGS, FakeStore(), CHATS, list(booking_tools))
        made.update(router=router, archive=archive, bookings=bookings)
        return graph

    return build, made


async def run(graph, question="q"):
    return await graph.ainvoke({"messages": [{"role": "user", "content": question}]})


# --- routing ---

async def test_archive_question_reaches_only_the_archive_agent(wired):
    build, made = wired
    await run(build("archive"))
    assert (made["archive"].calls, made["bookings"].calls) == (1, 0)


async def test_booking_question_reaches_only_the_bookings_agent(wired):
    build, made = wired
    await run(build("bookings"))
    assert (made["archive"].calls, made["bookings"].calls) == (0, 1)


async def test_out_of_scope_runs_no_agent_at_all(wired):
    """The whole point of routing this at the supervisor: a weather question
    must not pay for an agent run that ends in a refusal."""
    build, made = wired
    result = await run(build("out_of_scope"), "what is the weather?")
    assert (made["archive"].calls, made["bookings"].calls) == (0, 0)
    response = result["structured_response"]
    assert isinstance(response, NoInfo)
    assert response.reason == "out_of_scope"


async def test_out_of_scope_still_puts_a_message_in_the_stream(wired):
    """Chat UIs render `messages`; a refusal with no message is a blank bubble."""
    build, _ = wired
    result = await run(build("out_of_scope"))
    assert any(getattr(m, "text", "") for m in result["messages"])


async def test_router_sees_the_conversation_not_just_the_last_turn(wired):
    """A follow-up like 'and tomorrow?' only routes correctly with context."""
    build, made = wired
    graph = build("bookings")
    await graph.ainvoke({"messages": [
        {"role": "user", "content": "today's bookings?"},
        {"role": "assistant", "content": "3 bookings"},
        {"role": "user", "content": "and tomorrow?"},
    ]})
    assert len(made["router"].calls[0]) >= 4  # system prompt + 3 turns


# --- degraded mode ---

async def test_booking_question_degrades_gracefully_without_mcp_tools(wired):
    """If the MCP server or studio API is down, booking questions must return a
    clear NoInfo — not crash, and not take the archive down with them."""
    build, made = wired
    result = await run(build("bookings", booking_tools=()))
    response = result["structured_response"]
    assert isinstance(response, NoInfo)
    assert "not reachable" in response.message
    assert made["archive"].calls == 0


async def test_archive_still_works_without_mcp_tools(wired):
    build, made = wired
    await run(build("archive", booking_tools=()))
    assert made["archive"].calls == 1
