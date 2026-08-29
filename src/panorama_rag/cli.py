"""Command-line interface: login / backfill / sync / status."""

import argparse
import asyncio
import logging
import uuid

from . import db as db_module
from .agent import ask, build_checkpointer
from .booking_tools import load_booking_tools
from .supervisor import build_supervisor
from .chunking import ChunkParams
from .config import get_settings, parse_filter
from .embedding import build_embeddings
from .indexer import run_index
from .ingest import run_backfill, run_sync
from .preview import run_preview
from .rendering import render
from .telegram_client import TelegramSource, build_client, login, qr_login, start_client
from .vectorstore import build_store, build_store_async, verify_collection

log = logging.getLogger("panorama_rag.cli")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="panorama-rag", description="Telegram ingestion layer")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="Interactive login; prints a session string for TG_SESSION")
    sub.add_parser("qr-login", help="Log in by scanning a QR code (no SMS/app code needed)")
    sub.add_parser("backfill", help="Backfill full history for all dialogs")
    sub.add_parser("sync", help="Incrementally ingest new messages since last run")
    sub.add_parser("status", help="Print per-chat message counts and sync state")
    p_preview = sub.add_parser(
        "preview", help="Dry run: print a small sample of fetched data (no DB writes)"
    )
    p_preview.add_argument("--chats", type=int, default=3, help="how many dialogs to sample (default 3)")
    p_preview.add_argument("--messages", type=int, default=5, help="messages per dialog (default 5)")
    p_preview.add_argument("--chat", default=None, help="only this chat (id or @username)")
    p_index = sub.add_parser(
        "index", help="Chunk messages, embed them, and store them in Chroma Cloud"
    )
    p_index.add_argument("--chat", default=None, help="only this chat (id or @username)")
    p_index.add_argument("--dry-run", action="store_true",
                         help="print sample chunks and counts; no API calls, no writes")
    p_index.add_argument("--rebuild", action="store_true",
                         help="ignore stored hashes and re-embed from scratch")
    p_index.add_argument("--samples", type=int, default=2,
                         help="chunks to print per chat in --dry-run (default 2)")
    p_ask = sub.add_parser(
        "ask", help="Ask the RAG agent one question about your chat history"
    )
    p_ask.add_argument("question", help="the question, in quotes")
    p_ask.add_argument("--json", action="store_true", help="print the structured response as JSON")
    p_ask.add_argument("--debug-scores", action="store_true",
                       help="also print the relevance score of every retrieved chunk")
    sub.add_parser("chat", help="Interactive REPL with the agent; remembers the conversation")
    return parser


async def _cmd_login() -> None:
    settings = get_settings()
    session_str = await login(settings)
    print("\nLogin successful. Add this line to your .env:\n")
    print(f"TG_SESSION={session_str}\n")


async def _cmd_qr_login() -> None:
    settings = get_settings()
    session_str = await qr_login(settings)
    print("\nLogin successful. Add this line to your .env:\n")
    print(f"TG_SESSION={session_str}\n")


async def _require_db(settings):
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is required (see .env.example)")
    pool = await db_module.connect(settings.database_url)
    async with pool.acquire() as conn:
        await db_module.apply_schema(conn)
    return pool


class _DbAdapter:
    """Binds the db module's functions to a pooled connection for ingest.py."""

    def __init__(self, pool):
        self._pool = pool

    async def _run(self, fn, *args):
        async with self._pool.acquire() as conn:
            return await fn(conn, *args)

    async def upsert_chats(self, chats):
        await self._run(db_module.upsert_chats, chats)

    async def upsert_senders(self, senders):
        await self._run(db_module.upsert_senders, senders)

    async def upsert_messages(self, messages):
        await self._run(db_module.upsert_messages, messages)

    async def get_sync_state(self, chat_id):
        return await self._run(db_module.get_sync_state, chat_id)

    async def update_sync_state(self, chat_id, newest, oldest, backfill_complete):
        async with self._pool.acquire() as conn:
            await db_module.update_sync_state(conn, chat_id, newest, oldest, backfill_complete)


async def _cmd_ingest(kind: str) -> None:
    settings = get_settings()
    pool = await _require_db(settings)
    client = build_client(settings)
    await start_client(client, settings)
    try:
        source = TelegramSource(client)
        adapter = _DbAdapter(pool)
        include = parse_filter(settings.include_chats)
        exclude = parse_filter(settings.exclude_chats)
        runner = run_backfill if kind == "backfill" else run_sync
        await runner(
            source, adapter, batch_size=settings.batch_size,
            include=include, exclude=exclude,
        )
    finally:
        await client.disconnect()
        await pool.close()


async def _cmd_preview(args) -> None:
    settings = get_settings()
    client = build_client(settings)
    await start_client(client, settings)
    try:
        await run_preview(
            client, n_chats=args.chats, n_messages=args.messages, only=args.chat
        )
    finally:
        await client.disconnect()


class _ReadAdapter:
    """Binds the db module's index reads to a pooled connection."""

    def __init__(self, pool):
        self._pool = pool

    async def fetch_chats(self):
        async with self._pool.acquire() as conn:
            return await db_module.fetch_index_chats(conn)

    async def fetch_messages(self, chat_id):
        async with self._pool.acquire() as conn:
            return await db_module.fetch_index_messages(conn, chat_id)


def _make_sampler(n: int):
    def on_sample(chat, chunks):
        print(f"\n=== CHAT id={chat.id} title={chat.title!r} chunks={len(chunks)} ===")
        for c in chunks[:n]:
            print(f"\n--- {c.id} · {c.metadata['n_messages']} msgs · "
                  f"{c.metadata['senders']} ---")
            print(c.text)
    return on_sample


async def _cmd_index(args) -> None:
    settings = get_settings()
    pool = await _require_db(settings)
    try:
        params = ChunkParams(
            target_tokens=settings.chunk_target_tokens,
            overlap_tokens=settings.chunk_overlap_tokens,
            hard_gap_seconds=settings.chunk_hard_gap_seconds,
        )
        store = None
        if not args.dry_run:
            store = build_store(settings, build_embeddings(settings))
            verify_collection(store, settings)
        stats = await run_index(
            _ReadAdapter(pool), store, params,
            batch_size=settings.chroma_upsert_batch,
            include=parse_filter(settings.include_chats),
            exclude=parse_filter(settings.exclude_chats),
            only=args.chat, dry_run=args.dry_run, rebuild=args.rebuild,
            on_sample=_make_sampler(args.samples) if args.dry_run else None,
        )
        if args.dry_run:
            print(f"\nDry run complete — {stats.chunks} chunk(s) would be produced, "
                  f"{stats.upserted} embedded. NOTHING was sent to OpenAI or Chroma.")
    finally:
        await pool.close()


async def load_chats(settings):
    """Snapshot the chat list, then close the pool.

    Shared with `graph.make_graph`, which awaits it directly instead of nesting
    event loops.
    """
    pool = await _require_db(settings)
    try:
        async with pool.acquire() as conn:
            return await db_module.fetch_index_chats(conn)
    finally:
        await pool.close()


async def _build_session(settings, *, debug_scores: bool = False):
    """Assemble the supervisor: chat snapshot, vector store, and MCP booking tools.

    Booking tools are optional on purpose — if the MCP server or the Panorama API
    is unreachable, the archive half must still work rather than the whole
    assistant failing to start.
    """
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per API call, unhelpful here
    if debug_scores:
        logging.getLogger("panorama_rag.retrieval").setLevel(logging.DEBUG)
    chats = await load_chats(settings)
    store = await build_store_async(settings)
    try:
        booking_tools = await load_booking_tools(settings)
    except Exception as err:
        log.warning("booking tools unavailable (%s); archive questions still work", err)
        booking_tools = []
    return build_supervisor(settings, store, chats, booking_tools,
                            checkpointer=build_checkpointer())


async def _cmd_ask(args) -> None:
    settings = get_settings()
    agent = await _build_session(settings, debug_scores=args.debug_scores)
    response = await ask(agent, args.question, thread_id=str(uuid.uuid4()))
    if args.json:
        print(response.model_dump_json(indent=2))
    else:
        print("\n" + render(response))


async def _cmd_chat() -> None:
    settings = get_settings()
    agent = await _build_session(settings)
    thread_id = str(uuid.uuid4())  # one thread for the session, so follow-ups have context
    print("Ask about your chat history. Follow-up questions keep context. "
          "Type 'exit' or press Ctrl-D to quit.")
    while True:
        try:
            question = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not question:
            continue
        if question.lower() in ("exit", "quit"):
            return
        try:
            print("\n" + render(await ask(agent, question, thread_id=thread_id)))
        except Exception:  # one bad turn must not end the session
            log.exception("that question failed, try another")


async def _cmd_status() -> None:
    settings = get_settings()
    pool = await _require_db(settings)
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT c.id, c.title,
                       count(m.message_id) AS msgs,
                       s.backfill_complete
                FROM tg_chats c
                LEFT JOIN tg_messages m ON m.chat_id = c.id
                LEFT JOIN tg_sync_state s ON s.chat_id = c.id
                GROUP BY c.id, c.title, s.backfill_complete
                ORDER BY msgs DESC
                """
            )
        for r in rows:
            done = "done" if r["backfill_complete"] else "pending"
            print(f"{r['id']:>16}  {r['msgs']:>8}  [{done}]  {r['title'] or ''}")
    finally:
        await pool.close()


def _dispatch(args) -> None:
    if args.command == "login":
        asyncio.run(_cmd_login())
    elif args.command == "qr-login":
        asyncio.run(_cmd_qr_login())
    elif args.command in ("backfill", "sync"):
        asyncio.run(_cmd_ingest(args.command))
    elif args.command == "preview":
        asyncio.run(_cmd_preview(args))
    elif args.command == "index":
        asyncio.run(_cmd_index(args))
    elif args.command == "ask":
        asyncio.run(_cmd_ask(args))
    elif args.command == "chat":
        asyncio.run(_cmd_chat())
    elif args.command == "status":
        asyncio.run(_cmd_status())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = build_parser().parse_args()
    try:
        _dispatch(args)
    except RuntimeError as err:
        # Configuration problems are the user's to fix, not stack traces to read.
        raise SystemExit(f"error: {err}") from None


if __name__ == "__main__":
    main()
