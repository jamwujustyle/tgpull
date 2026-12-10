import argparse
import asyncio
import os
import sqlite3
import sys
from pathlib import Path

from telethon.errors import FloodWaitError, UnauthorizedError

from . import __version__
from .bundle import local_stamp, write_bundle
from .config import INBOX_ROOT, SESSION_FILE
from .convert import display
from .pick import chat_selection, count, saved_selection, saved_waiting
from .tg import FORWARD_HINT, NOT_LOGGED_IN, NothingToPull, UserError, connect, describe_kind, list_dialogs, login
from .when import parse_when

EXIT_NOTHING = 3
COMMANDS = {"saved", "chat", "chats", "login", "status", "logout"}

EXAMPLES = """\
examples:
  tg-pull                       what you forwarded to Saved Messages, and everything
                                between the first and the last of them
  tg-pull --onward              from the first forwarded message to the newest in that chat
  tg-pull alice                 what Alice wrote since your last message to her
  tg-pull alice --last 20       the last 20 messages
  tg-pull alice --since 14:30   also 2h, 1d, today, yesterday, 2026-12-10
  tg-pull alice --from "words"  from the newest message containing those words
  tg-pull chats                 your recent chats
"""


async def save(selection, args) -> None:
    result = await write_bundle(
        selection,
        root=Path(args.out).expanduser(),
        max_file_bytes=int(args.max_file_mb * 1024 * 1024),
        fetch_chatgpt=not args.no_chatgpt,
    )
    parts = [count(result.images, "image"), count(result.videos, "video"),
             count(result.files, "other file"), count(result.chatgpt, "ChatGPT chat")]
    parts = [p for p in parts if not p.startswith("0 ")]
    print(f"Saved {count(result.messages, 'message')}" + (f": {', '.join(parts)}." if parts else "."))
    for source in selection.sources:
        print(f"  {source}")
    if result.problems:
        print("Not everything came through:")
        for problem in result.problems:
            print(f"  {problem}")
    for hint in selection.hints:
        print(f"Note: {hint}")
    print(result.request)


async def run_saved(args) -> None:
    client = await connect()
    try:
        selection, commit = await saved_selection(
            client, again=args.again, onward=args.onward, exact=args.exact, cap=args.max_messages)
        await save(selection, args)
        commit()
    finally:
        await client.disconnect()


async def run_chat(args) -> None:
    try:
        since = parse_when(args.since) if args.since else None
        until = parse_when(args.until) if args.until else None
    except ValueError as exc:
        raise UserError(str(exc))
    if until and not since:
        raise UserError("--until needs --since.")
    if args.last is not None and args.last < 1:
        raise UserError("--last needs a number above 0.")
    client = await connect()
    try:
        selection = await chat_selection(
            client, args.query, unread=args.unread, last=args.last,
            since=since, until=until, words=args.words, cap=args.max_messages,
        )
        await save(selection, args)
    finally:
        await client.disconnect()


async def run_chats(args) -> None:
    client = await connect()
    try:
        dialogs = await list_dialogs(client, args.query, args.limit)
        if not dialogs:
            print("No chats found.")
        for dialog in dialogs:
            unread = f"{dialog.unread_count} unread" if dialog.unread_count else ""
            print(f"{dialog.id:>15}  {describe_kind(dialog.entity):<7}  {unread:>10}  {dialog.name}")
    finally:
        await client.disconnect()


async def run_login(args) -> None:
    await login(use_phone=args.phone, own_keys=args.own_keys)


async def run_status(args) -> None:
    client = await connect()
    try:
        me = await client.get_me()
        print(f"Logged in as {display(me)}. Session: {SESSION_FILE}")
        waiting = await saved_waiting(client)
        if waiting:
            print(f"Saved Messages: {count(len(waiting), 'new message')} from {local_stamp(waiting[-1].date)}. "
                  f"Run `tg-pull` to take {'it' if len(waiting) == 1 else 'them'}.")
        else:
            print(f"Saved Messages: nothing new. {FORWARD_HINT}")
        latest = Path(args.out).expanduser() / "latest"
        if latest.exists():
            print(f"Latest bundle: {latest.resolve() / 'request.md'}")
    finally:
        await client.disconnect()


async def run_logout(args) -> None:
    client = await connect()
    await client.log_out()
    print("Logged out. The session on this computer is gone.")


def add_bundle_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", metavar="DIR", default=str(INBOX_ROOT), help="where bundles go (default: %(default)s)")
    parser.add_argument("--max-file-mb", metavar="MB", type=float, default=50, help="skip files larger than this (default: 50)")
    parser.add_argument("--max-messages", metavar="N", type=int, default=300, help="refuse bigger selections (default: 300)")
    parser.add_argument("--no-chatgpt", action="store_true", help="don't open shared ChatGPT links")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tg-pull",
        usage="tg-pull [chat] [options]",
        description="Save Telegram messages (text, screenshots, files, shared ChatGPT chats) "
                    "as a folder an AI agent can read.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"tg-pull {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command")

    saved = sub.add_parser("saved", help="what you forwarded to Saved Messages (the default)")
    reach = saved.add_mutually_exclusive_group()
    reach.add_argument("--onward", action="store_true",
                       help="go on from the first forwarded message to the newest in that chat")
    reach.add_argument("--exact", action="store_true",
                       help="only the forwarded messages, nothing between them")
    saved.add_argument("--again", action="store_true", help="repeat the previous pull")
    add_bundle_options(saved)
    saved.set_defaults(func=run_saved)

    chat = sub.add_parser("chat", help="straight from a chat: tg-pull <chat> [range]",
                          description="With no range: what the others wrote last, back to your message before it.")
    chat.add_argument("query", metavar="chat", help="chat name (or part of it), @username or id")
    mode = chat.add_mutually_exclusive_group()
    mode.add_argument("--last", type=int, metavar="N", help="the last N messages")
    mode.add_argument("--since", metavar="WHEN", help="since HH:MM, 30m, 2h, 1d, today, yesterday or YYYY-MM-DD[ HH:MM]")
    mode.add_argument("--from", dest="words", metavar="WORDS", help="from the newest message containing these words")
    mode.add_argument("--unread", action="store_true", help="the unread messages (doesn't mark them read)")
    chat.add_argument("--until", metavar="WHEN", help="with --since: stop at this time")
    add_bundle_options(chat)
    chat.set_defaults(func=run_chat)

    chats = sub.add_parser("chats", help="list recent chats with unread counts")
    chats.add_argument("query", nargs="?", help="only chats matching this name")
    chats.add_argument("--limit", type=int, default=30)
    chats.set_defaults(func=run_chats)

    login_cmd = sub.add_parser("login", help="log in (one time) with a QR code")
    login_cmd.add_argument("--phone", action="store_true", help="log in with phone number and code instead of a QR code")
    login_cmd.add_argument("--own-keys", action="store_true",
                           help="use your own app keys from my.telegram.org instead of the built-in ones")
    login_cmd.set_defaults(func=run_login)
    status = sub.add_parser("status", help="show the login, what waits in Saved Messages and the latest bundle")
    status.add_argument("--out", metavar="DIR", default=str(INBOX_ROOT), help=argparse.SUPPRESS)
    status.set_defaults(func=run_status)
    sub.add_parser("logout", help="end the Telegram session on this computer").set_defaults(func=run_logout)
    return parser


def with_command(argv: list[str]) -> list[str]:
    """`tg-pull` alone means `saved`, and a first word that is no command is a chat name."""
    if argv and argv[0] in ("-h", "--help", "--version"):
        return argv
    if not argv or argv[0].startswith("-"):
        return ["saved", *argv]
    if argv[0] not in COMMANDS:
        return ["chat", *argv]
    return argv


def explain(exc: Exception) -> str:
    if isinstance(exc, UnauthorizedError):
        return NOT_LOGGED_IN
    if isinstance(exc, FloodWaitError):
        return f"Telegram asks to wait {exc.seconds} seconds before the next request. Try again then."
    if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc):
        return "another tg-pull is running. Wait for it to finish and try again."
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return f"can't reach Telegram ({exc or type(exc).__name__}). Check the internet connection and try again."
    return f"{type(exc).__name__}: {exc}. Set TGPULL_DEBUG=1 to see the full error."


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(with_command(list(sys.argv[1:] if argv is None else argv)))
    try:
        asyncio.run(args.func(args))
        return 0
    except NothingToPull as exc:
        print(f"tg-pull: {exc}", file=sys.stderr)
        return EXIT_NOTHING
    except UserError as exc:
        print(f"tg-pull: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if os.environ.get("TGPULL_DEBUG"):
            raise
        print(f"tg-pull: {explain(exc)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
