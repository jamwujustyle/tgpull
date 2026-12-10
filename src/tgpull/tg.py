import asyncio
import re
from collections import Counter
from datetime import datetime, timezone
from getpass import getpass

from telethon import TelegramClient, functions, types
from telethon.errors import ApiIdInvalidError, PasswordHashInvalidError, SessionPasswordNeededError

from . import __version__
from .config import (
    INBOX_ABOUT, INBOX_TITLE, SESSION_BASE, SESSION_FILE, Credentials, ensure_config_dir,
    load_credentials, load_state, protect_session, save_credentials, save_state, CREDENTIALS_FILE,
)
from .convert import display, reply_target, to_item
from .model import Selection
from .bundle import slugify
from .qr import QrScreen


class UserError(Exception):
    pass


class NothingToPull(Exception):
    pass


FORWARD_HINT = (
    f'In Telegram: right-click the first message → Select, click the others, '
    f'then Forward → "{INBOX_TITLE}".'
)


def make_client(creds: Credentials) -> TelegramClient:
    ensure_config_dir()
    return TelegramClient(
        str(SESSION_BASE), creds.api_id, creds.api_hash,
        device_model="tg-pull", system_version="Linux", app_version=__version__,
    )


async def connect() -> TelegramClient:
    creds = load_credentials()
    if creds is None or not SESSION_FILE.exists():
        raise UserError("not logged in. Run `tg-pull login` in your own terminal first.")
    client = make_client(creds)
    await client.connect()
    protect_session()
    if not await client.is_user_authorized():
        await client.disconnect()
        raise UserError("the Telegram session has ended. Run `tg-pull login` in your own terminal.")
    return client


def prompt_credentials() -> Credentials:
    print("tg-pull needs a Telegram API app for your account (one time):")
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


async def login(use_phone: bool = False) -> None:
    creds = load_credentials() or prompt_credentials()
    client = make_client(creds)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            if use_phone:
                await client.start(phone=lambda: input("Phone number with country code: ").strip())
            else:
                await qr_sign_in(client)
        protect_session()
        me = await client.get_me()
        print(f"Logged in as {display(me)}.")
        inbox = await ensure_inbox(client, create=True)
        print_inbox_help(inbox)
    except ApiIdInvalidError:
        CREDENTIALS_FILE.unlink(missing_ok=True)
        raise UserError("Telegram rejected api_id/api_hash. Run `tg-pull login` again and re-enter them.")
    finally:
        await client.disconnect()


def print_inbox_help(inbox) -> None:
    print(f'Inbox channel: "{inbox.title}" (private, only you are in it).')
    print("To send messages to your agent:")
    print('  1. In Telegram, right-click the first message → Select, then click the other messages.')
    print(f'  2. Click Forward and pick "{inbox.title}".')
    print("  3. Run `tg-pull` (or /tg in Claude Code).")


async def find_channel(client: TelegramClient, channel_id: int):
    try:
        entity = await client.get_entity(types.PeerChannel(channel_id))
        if isinstance(entity, types.Channel) and not entity.left:
            return entity
    except Exception:
        pass
    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        if isinstance(entity, types.Channel) and entity.id == channel_id:
            return entity
    return None


async def latest_id(client: TelegramClient, entity) -> int:
    newest = await client.get_messages(entity, limit=1)
    return newest[0].id if newest else 0


async def ensure_inbox(client: TelegramClient, create: bool):
    state = load_state()
    inbox_id = state.get("inbox_id")
    if inbox_id:
        entity = await find_channel(client, inbox_id)
        if entity is not None:
            return entity
    if not create:
        raise UserError(f'the "{INBOX_TITLE}" channel is missing. Run `tg-pull setup` to create it again.')

    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        if isinstance(entity, types.Channel) and entity.creator and entity.title == INBOX_TITLE and entity.broadcast:
            state.update(inbox_id=entity.id, inbox_last_id=await latest_id(client, entity))
            save_state(state)
            return entity

    result = await client(functions.channels.CreateChannelRequest(
        title=INBOX_TITLE, about=INBOX_ABOUT, broadcast=True,
    ))
    channel = result.chats[0]
    state.update(inbox_id=channel.id, inbox_last_id=0)
    state.pop("inbox_last_batch", None)
    save_state(state)
    return channel


def is_content(message) -> bool:
    return message is not None and not isinstance(message, types.MessageService)


async def messages_between(client, entity, first: int, last: int, cap: int) -> list:
    found = []
    async for message in client.iter_messages(entity, min_id=first - 1, max_id=last + 1, reverse=True):
        if message.id > last:
            break
        if is_content(message):
            found.append(message)
        if len(found) > cap:
            raise UserError(f"more than {cap} messages in that range. Raise --max-messages to take them all.")
    return found


def inbox_title(items) -> tuple[str, str]:
    senders = Counter(i.sender for i in items if not i.note and not i.is_you)
    names = [name for name, _ in senders.most_common(3)]
    if not names:
        return "your notes", "notes"
    more = " and others" if len(senders) > 3 else ""
    return f"forwarded messages from {', '.join(names)}{more}", slugify(names[0])


async def inbox_selection(client, *, again: bool, peek: bool, cap: int):
    inbox = await ensure_inbox(client, create=False)
    state = load_state()

    if again:
        batch = state.get("inbox_last_batch")
        if not batch:
            raise NothingToPull("there is no earlier inbox pull to repeat.")
        messages = await messages_between(client, inbox, batch[0], batch[1], cap)
    else:
        after = int(state.get("inbox_last_id", 0))
        messages = []
        async for message in client.iter_messages(inbox, min_id=after, reverse=True, limit=cap + 1):
            if is_content(message):
                messages.append(message)
        if len(messages) > cap:
            raise UserError(f"more than {cap} new messages in the inbox. Raise --max-messages to take them all.")

    if not messages:
        raise NothingToPull(f"the inbox has no new messages. {FORWARD_HINT} Then run this again.")

    me = await client.get_me()
    items = [to_item(m, client=client, inbox=True, me_id=me.id) for m in messages]
    title, slug = inbox_title(items)
    first, last = messages[0].id, messages[-1].id
    source = f'forwarded to "{INBOX_TITLE}" (inbox posts #{first}–#{last})'

    def commit() -> None:
        if peek or again:
            return
        fresh = load_state()
        fresh.update(inbox_last_id=last, inbox_last_batch=[first, last])
        save_state(fresh)

    return Selection(title=title, source=source, slug=slug, items=items), commit


def describe_kind(entity) -> str:
    if isinstance(entity, types.User):
        return "bot" if entity.bot else "user"
    if isinstance(entity, types.Chat):
        return "group"
    if isinstance(entity, types.Channel):
        return "group" if entity.megagroup else "channel"
    return "chat"


async def list_dialogs(client, query: str | None, limit: int) -> list:
    wanted = (query or "").casefold()
    found = []
    async for dialog in client.iter_dialogs(limit=None if wanted else limit):
        if wanted and wanted not in (dialog.name or "").casefold():
            continue
        found.append(dialog)
        if len(found) >= limit:
            break
    return found


async def find_dialog(client, query: str):
    text = query.strip()
    dialogs = [d async for d in client.iter_dialogs(limit=500)]

    if re.fullmatch(r"-?\d+", text):
        number = int(text)
        matches = [d for d in dialogs if d.id == number or d.entity.id == abs(number)]
    elif text.startswith("@"):
        handle = text[1:].casefold()
        matches = [d for d in dialogs if (getattr(d.entity, "username", None) or "").casefold() == handle]
    else:
        folded = text.casefold()
        matches = [d for d in dialogs if (d.name or "").casefold() == folded]
        if not matches:
            matches = [d for d in dialogs if folded in (d.name or "").casefold()]

    if not matches:
        raise UserError(f"no chat matches {query!r}. Run `tg-pull chats {query}` to search.")
    if len(matches) > 1:
        rows = "\n".join(f"  {d.id}  {d.name} ({describe_kind(d.entity)})" for d in matches[:15])
        raise UserError(f"several chats match {query!r}:\n{rows}\nRun it again with the chat's id or full name.")
    return matches[0]


async def expand_albums(client, entity, messages: list) -> list:
    if not messages:
        return messages
    have = {m.id for m in messages}
    groups = {m.grouped_id for m in (messages[0], messages[-1]) if m.grouped_id}
    if not groups:
        return messages
    ids = []
    if messages[0].grouped_id:
        ids += range(max(1, messages[0].id - 9), messages[0].id)
    if messages[-1].grouped_id:
        ids += range(messages[-1].id + 1, messages[-1].id + 10)
    ids = [i for i in ids if i not in have]
    if not ids:
        return messages
    extra =[m for m in await client.get_messages(entity, ids=ids) if is_content(m) and m.grouped_id in groups]
    return sorted(messages + extra, key=lambda m: m.id)


async def known_messages(client, entity, messages: list) -> dict:
    known = {m.id: m for m in messages}
    wanted = []
    for message in messages:
        target = reply_target(message)
        if target and target not in known and target not in wanted:
            wanted.append(target)
    if wanted:
        for message in await client.get_messages(entity, ids=wanted):
            if is_content(message):
                known[message.id] = message
    return known


async def chat_selection(client, query: str, *, unread: bool, last: int | None,
                         since: datetime | None, until: datetime | None, cap: int) -> Selection:
    dialog = await find_dialog(client, query)
    entity = dialog.entity
    name = dialog.name or "chat"
    messages = []

    if unread:
        if not dialog.unread_count:
            raise NothingToPull(f'no unread messages in "{name}". Use --last N or --since HH:MM instead.')
        after = dialog.dialog.read_inbox_max_id
        async for message in client.iter_messages(entity, min_id=after, reverse=True, limit=cap + 1):
            if is_content(message):
                messages.append(message)
        how = f"{dialog.unread_count} unread"
    elif last:
        if last > cap:
            raise UserError(f"--last {last} is over --max-messages {cap}.")
        messages = [m for m in reversed(await client.get_messages(entity, limit=last)) if is_content(m)]
        how = f"last {last}"
    else:
        async for message in client.iter_messages(entity, offset_date=until):
            if message.date < since:
                break
            if is_content(message):
                messages.append(message)
            if len(messages) > cap:
                break
        messages.reverse()
        how = f"since {since:%d %b %H:%M}" + (f" until {until:%d %b %H:%M}" if until else "")

    if len(messages) > cap:
        raise UserError(f"more than {cap} messages selected. Raise --max-messages to take them all.")
    if not messages:
        raise NothingToPull(f'no messages in "{name}" for that selection.')

    messages = await expand_albums(client, entity, messages)
    known = await known_messages(client, entity, messages)
    items = [to_item(m, client=client, known=known) for m in messages]
    source = f'chat "{name}", {how} messages (#{messages[0].id}–#{messages[-1].id})'
    return Selection(title=name, source=source, slug=slugify(name), items=items)


async def inbox_waiting(client) -> tuple[object, int]:
    inbox = await ensure_inbox(client, create=False)
    after = int(load_state().get("inbox_last_id", 0))
    waiting = 0
    async for message in client.iter_messages(inbox, min_id=after, reverse=True, limit=200):
        if is_content(message):
            waiting += 1
    return inbox, waiting
