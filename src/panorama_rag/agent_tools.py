"""LangChain tools the agent calls to reach the chat history.

Built by a factory rather than declared at module scope: the tools need the
Chroma store and the chat list, and closing over them avoids module-level state.
The chat snapshot is fetched once by the caller (via `db.fetch_index_chats`), so
`list_chats` needs no I/O at all.
"""

import logging

from langchain.tools import tool

from . import retrieval

log = logging.getLogger("panorama_rag.agent_tools")


def resolve_chat(name: str, chats) -> int | None:
    """Map a chat name the model wrote to a chat id.

    Accepts a title, a @username, a bare username, or a numeric id, matching
    case-insensitively and on substrings — the model will rarely reproduce a
    title like 'Panorama Studio Team📷' exactly.
    """
    needle = name.strip().lstrip("@").casefold()
    if not needle:
        return None

    if needle.lstrip("-").isdigit():
        return int(needle)

    for chat in chats:  # exact matches win over substrings
        if (chat.title or "").casefold() == needle or (chat.username or "").casefold() == needle:
            return chat.id
    for chat in chats:
        if needle in (chat.title or "").casefold():
            return chat.id
    return None


def build_tools(store, chats, *, k: int, min_relevance: float) -> list:
    """Return the tool list for `create_agent`."""

    @tool
    async def search_chat_history(query: str, chat: str = "", after: str = "",
                                  before: str = "") -> str:
        """Search the user's Telegram chat history for conversations matching a query.

        This is the ONLY source of truth. It searches meaning, not keywords, so
        phrase the query as the topic you are looking for.

        The archive is mostly Ukrainian and Russian. An English query matches
        poorly against it, so when results look weak or unrelated, search again
        with the query translated into Ukrainian or Russian.

        Args:
            query: What to look for, as a topic or phrase.
            chat: Optional. Restrict to one chat by title or @username.
            after: Optional. Only conversations on or after this ISO date (YYYY-MM-DD).
            before: Optional. Only conversations on or before this ISO date (YYYY-MM-DD).
        """
        chat_id = None
        if chat:
            chat_id = resolve_chat(chat, chats)
            if chat_id is None:
                known = ", ".join(sorted(c.title or str(c.id) for c in chats)[:15])
                return (f"No chat matches {chat!r}. Call list_chats to see the real "
                        f"names, or search without the chat filter. Some chats: {known}")
        hits = await retrieval.search(store, query, k=k, min_relevance=min_relevance,
                                      chat_id=chat_id, after=after or None,
                                      before=before or None)
        return retrieval.format_hits(hits)

    @tool
    async def list_chats(name_contains: str = "") -> str:
        """List the chats available in the archive, with their message-chunk counts.

        Use this to find a chat's real name before filtering a search by it.

        Args:
            name_contains: Optional. Only chats whose title contains this text.
        """
        needle = name_contains.strip().casefold()
        matched = [c for c in chats
                   if not needle or needle in (c.title or "").casefold()]
        if not matched:
            return f"No chats match {name_contains!r}."
        lines = [
            f"{c.title or '(no title)'} | id={c.id} | type={c.type}"
            + (f" | @{c.username}" if c.username else "")
            for c in matched[:60]
        ]
        suffix = f"\n... and {len(matched) - 60} more" if len(matched) > 60 else ""
        return "\n".join(lines) + suffix

    return [search_chat_history, list_chats]
