"""Turn a structured response into readable text.

Shared deliberately: the CLI prints this, and the agent appends it to the message
stream so chat UIs have something to show. One renderer means the web interface
can never drift from what the terminal reports.
"""

from .schemas import ConversationSummary, NoInfo, StudioDataAnswer


def render(response) -> str:
    """Format any member of the AgentResponse union for a human."""
    if isinstance(response, NoInfo):
        return f"No info ({response.reason})\n{response.message}"

    if isinstance(response, StudioDataAnswer):
        lines = [response.answer]
        if response.records:
            lines += ["", "Records:"] + [f"  - {r}" for r in response.records]
        if response.tools_used:
            lines += ["", f"Source: Panorama Studio API ({', '.join(response.tools_used)})"]
        return "\n".join(lines)

    if isinstance(response, ConversationSummary):
        lines = [response.summary, "", f"Period: {response.period}",
                 f"Participants: {', '.join(response.participants)}", "", "Key points:"]
        lines += [f"  - {point}" for point in response.key_points]
    else:  # FactualAnswer
        lines = [response.answer, "", f"Confidence: {response.confidence}"]

    if response.citations:
        lines += ["", "Sources:"]
        lines += [f"  - {c.chat_title} · {c.period} · {c.senders} [{c.chunk_id}]"
                  for c in response.citations]
    return "\n".join(lines)
