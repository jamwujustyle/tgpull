import asyncio
import re
from datetime import datetime, timezone
from getpass import getpass

from telethon import TelegramClient, types
from telethon.errors import ApiIdInvalidError, PasswordHashInvalidError, SessionPasswordNeededError

from . import __version__
from .config import (
    CREDENTIALS_FILE, SESSION_BASE, SESSION_FILE, Credentials, ensure_config_dir,
    load_credentials, own_credentials, protect_session, save_credentials,
)
from .convert import display
from .qr import QrScreen


class UserError(Exception):
    pass


class NothingToPull(Exception):
    pass


NOT_LOGGED_IN = "not logged in. Run `tg-pull login` in your own terminal and scan the QR code it shows."
FORWARD_HINT = (
    "In Telegram, select the first and the last message of the request and forward them to "
    "Saved Messages."
)
HOW_TO = f"""To hand messages to your agent:
  1. {FORWARD_HINT}
  2. Run `tg-pull` (or /tg in Claude Code). It takes those two and everything between them.
Or skip the forwarding: `tg-pull <chat name>` takes what they wrote since your last message."""


def make_client(creds: Credentials) -> TelegramClient:
    ensure_config_dir()
    return TelegramClient(
        str(SESSION_BASE), creds.api_id, creds.api_hash,
        device_model="tg-pull", system_version="Linux", app_version=__version__,
    )


async def connect() -> TelegramClient:
    if not SESSION_FILE.exists():
        raise UserError(NOT_LOGGED_IN)
    client = make_client(load_credentials())
    await client.connect()
    protect_session()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise UserError(NOT_LOGGED_IN)
    return client


def prompt_credentials() -> Credentials:
    print("To use your own Telegram app keys instead of the built-in ones:")
    print("  1. Open https://my.telegram.org and log in with your phone number.")
    print("  2. Open 'API development tools' and create an app")
    print("     (any title and short name, platform: Desktop).")
    print("  3. Copy api_id and api_hash below. They stay in ~/.config/tgpull.")
    api_id = input("api_id: ").strip()
    api_hash = getpass("api_hash (hidden): ").strip()
    if not api_id.isdigit() or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
        raise UserError("api_id should be a number and api_hash 32 hex characters. Run login again.")
    creds = Credentials(int(api_id), api_hash.lower())
    save_credentials(creds)
    return creds


QR_CODES = 10
PASSWORD_TRIES = 3


def ask_password() -> str:
    return getpass("Two-step verification password (hidden): ")


async def password_sign_in(client, ask=ask_password) -> None:
    for _ in range(PASSWORD_TRIES):
        try:
            await client.sign_in(password=ask())
            return
        except PasswordHashInvalidError:
            print("Wrong password, try again.")
    raise UserError("wrong two-step verification password. Run `tg-pull login` again.")


async def qr_sign_in(client, screen=None, ask=ask_password) -> None:
    screen = screen or QrScreen()
    qr = await client.qr_login()
    for number in range(QR_CODES):
        if number:
            await qr.recreate()
        screen.draw(qr.url)
        left = (qr.expires - datetime.now(timezone.utc)).total_seconds()
        try:
            await qr.wait(timeout=max(left, 15))
            return
        except asyncio.TimeoutError:
            continue
        except SessionPasswordNeededError:
            print("Scanned. Your account has two-step verification.")
            await password_sign_in(client, ask)
            return
    raise UserError("the QR code was not scanned in time. Run `tg-pull login` again.")


async def end_session() -> None:
    """Log out and drop the session file, so a login with other keys starts clean."""
    if SESSION_FILE.exists():
        client = make_client(load_credentials())
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client.log_out()
        except Exception:
            pass
        finally:
            await client.disconnect()
    for path in (SESSION_FILE, SESSION_FILE.with_suffix(".session-journal")):
        path.unlink(missing_ok=True)


async def login(use_phone: bool = False, own_keys: bool = False) -> None:
    if own_keys:
        await end_session()
        prompt_credentials()
    client = make_client(load_credentials())
    try:
        await client.connect()
        protect_session()
        if not await client.is_user_authorized():
            if use_phone:
                await client.start(phone=lambda: input("Phone number with country code: ").strip())
            else:
                await qr_sign_in(client)
        protect_session()
        me = await client.get_me()
        print(f"Logged in as {display(me)}.")
        print(HOW_TO)
    except ApiIdInvalidError:
        if own_credentials() is None:
            raise UserError("Telegram rejected the built-in app keys. Run `tg-pull login --own-keys` to use your own.")
        CREDENTIALS_FILE.unlink(missing_ok=True)
        raise UserError("Telegram rejected your api_id/api_hash. Run `tg-pull login --own-keys` to enter them "
                        "again, or `tg-pull login` to use the built-in ones.")
    finally:
        await client.disconnect()


def describe_kind(entity) -> str:
    if isinstance(entity, types.User):
        return "bot" if entity.bot else "user"
    if isinstance(entity, types.Chat):
        return "group"
    if isinstance(entity, types.Channel):
        return "group" if entity.megagroup else "channel"
    return "chat"


def match_dialogs(dialogs: list, query: str) -> list:
    """An id or @username picks one chat. A name tries exact, then start of a word, then anywhere."""
    text = query.strip()
    if re.fullmatch(r"-?\d+", text):
        number = int(text)
        by_id = [d for d in dialogs if d.id == number or d.entity.id == abs(number)]
        if by_id:
            return by_id
    wanted = text.removeprefix("@").casefold()
    by_username = [d for d in dialogs if (getattr(d.entity, "username", None) or "").casefold() == wanted]
    if by_username or text.startswith("@"):
        return by_username

    names = [(d, (d.name or "").casefold()) for d in dialogs]
    tests = (
        lambda name: name == wanted,
        lambda name: name.startswith(wanted) or any(word.startswith(wanted) for word in name.split()),
        lambda name: wanted in name,
    )
    for test in tests:
        found = [d for d, name in names if test(name)]
        if found:
            return found
    return []


async def list_dialogs(client, query: str | None, limit: int) -> list:
    dialogs = [d async for d in client.iter_dialogs(limit=None if query else limit)]
    if query:
        dialogs = match_dialogs(dialogs, query)
    return dialogs[:limit]


async def find_dialog(client, query: str):
    matches = match_dialogs([d async for d in client.iter_dialogs(limit=500)], query)
    if not matches:
        raise UserError(f"no chat matches {query!r}. `tg-pull chats` lists your recent chats.")
    if len(matches) > 1:
        rows = "\n".join(f"  {d.id}  {d.name} ({describe_kind(d.entity)})" for d in matches[:15])
        raise UserError(f"several chats match {query!r}:\n{rows}\nRun it again with the chat's id or full name.")
    return matches[0]
