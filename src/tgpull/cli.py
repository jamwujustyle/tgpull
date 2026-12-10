import argparse
import asyncio
import sys
from pathlib import Path

from . import __version__
from .bundle import write_bundle
from .config import CONFIG_DIR, INBOX_ROOT, SESSION_FILE
from .tg import (
    NothingToPull, UserError, chat_selection, connect, describe_kind, ensure_inbox, inbox_selection,
    inbox_waiting, list_dialogs, login, print_inbox_help,
)
from .convert import display
from .when import parse_when

EXIT_NOTHING = 3
SUBCOMMANDS = {"inbox", "chat", "chats", "login", "setup", "status", "logout"}


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


async def save(selection, args) -> None:
    result = await write_bundle(
        selection,
        root=Path(args.out).expanduser(),
        max_file_bytes=int(args.max_file_mb * 1024 * 1024),
        fetch_chatgpt=not args.no_chatgpt,
    )
    parts = [plural(result.images, "image"), plural(result.videos, "video"),
             plural(result.files, "other file"), plural(result.chatgpt, "ChatGPT chat")]
    parts = [p for p in parts if not p.startswith("0 ")]
    print(f"Saved {plural(result.messages, 'message')}" + (f": {', '.join(parts)}." if parts else "."))
    if result.problems:
        print("Not everything came through:")
        for problem in result.problems:
            print(f"  {problem}")
    print(result.request)


async def run_inbox(args) -> None:
    client = await connect()
    try:
        selection, commit = await inbox_selection(client, again=args.again, peek=args.peek, cap=args.max_messages)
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
    client = await connect()
    try:
        selection = await chat_selection(
            client, args.query, unread=args.unread, last=args.last,
            since=since, until=until, cap=args.max_messages,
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
    await login(use_phone=args.phone)


async def run_setup(args) -> None:
    client = await connect()
    try:
        print_inbox_help(await ensure_inbox(client, create=True))
    finally:
        await client.disconnect()


async def run_status(args) -> None:
    client = await connect()
    try:
        me = await client.get_me()
        print(f"Logged in as {display(me)}. Session: {SESSION_FILE}")
        inbox, waiting = await inbox_waiting(client)
        print(f'Inbox "{inbox.title}": {plural(waiting, "new message")} waiting.')
        latest = Path(args.out).expanduser() / "latest"
        if latest.exists():
            print(f"Latest bundle: {latest.resolve() / 'request.md'}")
    finally:
        await client.disconnect()


async def run_logout(args) -> None:
    client = await connect()
    await client.log_out()
    print(f"Logged out. The session is gone; api_id/api_hash stay in {CONFIG_DIR} for the next login.")


def add_bundle_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", default=str(INBOX_ROOT), help="where bundles go (default: %(default)s)")
    parser.add_argument("--max-file-mb", type=float, default=50, help="skip files larger than this (default: 50)")
    parser.add_argument("--max-messages", type=int, default=300, help="refuse bigger selections (default: 300)")
    parser.add_argument("--no-chatgpt", action="store_true", help="don't open shared ChatGPT links")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tg-pull",
        description="Save Telegram messages (text, screenshots, files, shared ChatGPT chats) "
                    "as a folder an AI agent can read. With no command, pulls the inbox.",
    )
    parser.add_argument("--version", action="version", version=f"tg-pull {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command")

    inbox = sub.add_parser("inbox", help="pull everything forwarded to the inbox since the last pull (default)")
    inbox.add_argument("--again", action="store_true", help="pull the previous inbox batch again")
    inbox.add_argument("--peek", action="store_true", help="don't mark these messages as pulled")
    add_bundle_options(inbox)
    inbox.set_defaults(func=run_inbox)

    chat = sub.add_parser("chat", help="pull straight from a chat without forwarding")
    chat.add_argument("query", help="chat name (or part of it), @username or id")
    mode = chat.add_mutually_exclusive_group(required=True)
    mode.add_argument("--unread", action="store_true", help="the unread messages (doesn't mark them read)")
    mode.add_argument("--last", type=int, metavar="N", help="the last N messages")
    mode.add_argument("--since", metavar="WHEN", help="since HH:MM, 30m, 2h, 1d or YYYY-MM-DD[ HH:MM]")
    chat.add_argument("--until", metavar="WHEN", help="with --since: stop at this time")
    add_bundle_options(chat)
    chat.set_defaults(func=run_chat)

    chats = sub.add_parser("chats", help="list chats (recent first) with unread counts")
    chats.add_argument("query", nargs="?", help="only chats whose name contains this")
    chats.add_argument("--limit", type=int, default=30)
    chats.set_defaults(func=run_chats)

    login_cmd = sub.add_parser("login", help="log in (one time) with a QR code and create the inbox channel")
    login_cmd.add_argument("--phone", action="store_true", help="log in with phone number and code instead of a QR code")
    login_cmd.set_defaults(func=run_login)
    sub.add_parser("setup", help="create the inbox channel again if it was deleted").set_defaults(func=run_setup)
    status = sub.add_parser("status", help="show the login, inbox and latest bundle")
    status.add_argument("--out", default=str(INBOX_ROOT))
    status.set_defaults(func=run_status)
    sub.add_parser("logout", help="end the Telegram session on this computer").set_defaults(func=run_logout)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in SUBCOMMANDS and argv[0] not in ("-h", "--help", "--version")):
        argv.insert(0, "inbox")
    args = build_parser().parse_args(argv)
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


if __name__ == "__main__":
    sys.exit(main())
