from collections import Counter
from datetime import datetime, timedelta, timezone

from telethon.errors import RPCError
from telethon.tl import types

from .bundle import local_stamp, slugify
from .config import load_state, save_state
from .convert import display, reply_target, to_item
from .model import Selection
from .tg import FORWARD_HINT, NothingToPull, UserError, find_dialog

SAVED = "me"
BATCH_GAP = timedelta(minutes=10)
FRESH = timedelta(hours=24)
LOOK_AHEAD = 50


def is_content(message) -> bool:
    return message is not None and not isinstance(message, (types.MessageService, types.MessageEmpty))


def count(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


async def gather(messages, cap: int, where: str) -> list:
    found = []
    async for message in messages:
        if not is_content(message):
            continue
        found.append(message)
        if len(found) > cap:
            raise UserError(f"more than {cap} messages {where}. Raise --max-messages to take them all.")
    return found


async def expand_albums(client, entity, messages: list) -> list:
    """An album is several messages. If the range starts or ends inside one, take the rest of it."""
    if not messages:
        return messages
    have = {m.id for m in messages}
    groups = {m.grouped_id for m in (messages[0], messages[-1]) if m.grouped_id}
    ids = []
    if messages[0].grouped_id:
        ids += range(max(1, messages[0].id - 9), messages[0].id)
    if messages[-1].grouped_id:
        ids += range(messages[-1].id + 1, messages[-1].id + 10)
    ids = [i for i in ids if i not in have]
    if not ids:
        return messages
    extra = [m for m in await client.get_messages(entity, ids=ids) if is_content(m) and m.grouped_id in groups]
    return sorted(messages + extra, key=lambda m: m.id)


async def known_messages(client, entity, messages: list) -> dict:
    """The messages plus the ones they reply to, so a reply can show what it answers."""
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


async def chat_items(client, entity, messages: list, origin: int) -> list:
    try:
        messages = await expand_albums(client, entity, messages)
        known = await known_messages(client, entity, messages)
    except (ValueError, RPCError):
        known = {m.id: m for m in messages}
    return [to_item(m, client=client, known=known, origin=origin) for m in messages]


# ---------------------------------------------------------------- a chat, by name

async def latest_turn(client, entity, name: str, cap: int) -> tuple[list, object]:
    """What the others wrote last, back to your message before it, plus anything after."""
    found, theirs = [], False
    async for message in client.iter_messages(entity):
        if not is_content(message):
            continue
        if message.out and theirs:
            found.reverse()
            return found, message
        theirs = theirs or not message.out
        found.append(message)
        if len(found) > cap:
            raise UserError(
                f'more than {cap} messages in "{name}" since you last wrote there. '
                f'Use --last N, --since WHEN or --from "words".'
            )
    found.reverse()
    return found, None


async def from_words(client, entity, name: str, words: str, cap: int) -> list:
    wanted = words.casefold()
    found = []
    async for message in client.iter_messages(entity):
        if not is_content(message):
            continue
        found.append(message)
        if wanted in (message.message or "").casefold():
            found.reverse()
            return found
        if len(found) >= cap:
            break
    raise UserError(f'no message with "{words}" in the last {len(found)} of "{name}".')


async def chat_selection(client, query: str, *, unread: bool = False, last: int | None = None,
                         since: datetime | None = None, until: datetime | None = None,
                         words: str | None = None, cap: int) -> Selection:
    dialog = await find_dialog(client, query)
    entity = dialog.entity
    name = dialog.name or "chat"

    if unread:
        if not dialog.unread_count:
            raise NothingToPull(f'no unread messages in "{name}". Leave --unread out to take their latest messages.')
        after = dialog.dialog.read_inbox_max_id
        messages = await gather(client.iter_messages(entity, min_id=after, reverse=True), cap, "unread")
        how = "unread messages"
    elif last:
        if last > cap:
            raise UserError(f"--last {last} is over --max-messages {cap}.")
        messages = [m for m in reversed(await client.get_messages(entity, limit=last)) if is_content(m)]
        how = f"the last {last} messages"
    elif since:
        messages = []
        async for message in client.iter_messages(entity, offset_date=until):
            if message.date < since:
                break
            if is_content(message):
                messages.append(message)
            if len(messages) > cap:
                raise UserError(f"more than {cap} messages in that time. Raise --max-messages to take them all.")
        messages.reverse()
        how = f"messages since {local_stamp(since)}" + (f" until {local_stamp(until)}" if until else "")
    elif words:
        messages = await from_words(client, entity, name, words, cap)
        how = f'messages from the one with "{words}" to the newest'
    else:
        messages, mine = await latest_turn(client, entity, name, cap)
        how = f"messages since yours of {local_stamp(mine.date)}" if mine else "all messages"

    if not messages:
        raise NothingToPull(f'no messages in "{name}" for that selection.')

    items = await chat_items(client, entity, messages, origin=dialog.id)
    return Selection(title=name, slug=slugify(name), items=items,
                     sources=[f'chat "{name}": {count(len(items), "message")} ({how})'])


# ---------------------------------------------------------------- what was forwarded to Saved Messages

async def saved_batch(client, state: dict, *, again: bool, cap: int, now: datetime | None = None) -> list:
    """The newest messages in Saved Messages that were saved together and not pulled yet."""
    if again:
        last = state.get("saved_last_batch")
        if not last:
            raise NothingToPull("there is no earlier pull to repeat.")
        batch = await gather(
            client.iter_messages(SAVED, min_id=last[0] - 1, max_id=last[1] + 1, reverse=True), cap, "in that pull")
        if not batch:
            raise NothingToPull("the messages of the last pull are no longer in Saved Messages. Forward them again.")
        return batch

    now = now or datetime.now(timezone.utc)
    batch = []
    async for message in client.iter_messages(SAVED, min_id=int(state.get("saved_last_id", 0))):
        if not is_content(message):
            continue
        if now - message.date > FRESH or (batch and batch[-1].date - message.date > BATCH_GAP):
            break
        batch.append(message)
        if len(batch) > cap:
            raise UserError(f"more than {cap} new messages in Saved Messages. Raise --max-messages to take them all.")
    batch.reverse()
    return batch


def saved_ref(copy) -> tuple[object, int] | None:
    header = copy.fwd_from
    if header is None or header.saved_from_peer is None or not header.saved_from_msg_id:
        return None
    return header.saved_from_peer, header.saved_from_msg_id


def same_message(copy, original) -> bool:
    first_sent = original.fwd_from.date if original.fwd_from else original.date
    return copy.fwd_from.date == first_sent


async def locate(client, batch: list) -> dict:
    """For each forward in Saved Messages, the message it was forwarded from, still in its own chat.

    Telegram records the chat and message id on a forward to Saved Messages. Channels and
    supergroups number their own messages. Private chats and small groups share one numbering,
    so those are looked up by id alone and the message itself says which chat it is in.
    """
    lookups: dict = {}
    for copy in batch:
        ref = saved_ref(copy)
        if ref:
            peer, message_id = ref
            channel = peer if isinstance(peer, types.PeerChannel) else None
            key = channel.channel_id if channel else None
            lookups.setdefault(key, (channel, {}))[1][copy.id] = message_id

    found = {}
    for channel, wanted in lookups.values():
        ids = list(dict.fromkeys(wanted.values()))
        try:
            try:
                originals = await client.get_messages(channel, ids=ids)
            except ValueError:
                await client.get_dialogs(limit=500)
                originals = await client.get_messages(channel, ids=ids)
        except (ValueError, RPCError):
            continue
        by_id = {m.id: m for m in originals if is_content(m)}
        for copy in batch:
            original = by_id.get(wanted.get(copy.id))
            if original is not None and same_message(copy, original):
                found[copy.id] = original
    return found


def in_topic(message) -> bool:
    header = message.reply_to
    return isinstance(header, types.MessageReplyHeader) and bool(header.forum_topic)


async def later_count(client, entity, after: int) -> int:
    later = 0
    async for message in client.iter_messages(entity, min_id=after, limit=LOOK_AHEAD + 1):
        later += is_content(message)
    return later


async def marked_range(client, name: str, marks: list, *, onward: bool, exact: bool, cap: int):
    """The messages to take from one chat, how to describe them, and a hint if newer ones were left."""
    marks = sorted(marks, key=lambda m: m.id)
    entity = marks[0].input_chat or marks[0].peer_id
    first, last = marks[0].id, marks[-1].id
    forwarded = "the message you forwarded" if len(marks) == 1 else f"the {len(marks)} messages you forwarded"
    messages, how, hint = marks, forwarded, None

    if any(in_topic(m) for m in marks) and not exact:
        how += "; this chat has topics, so nothing around them was added"
    elif not exact:
        try:
            if onward:
                messages = await gather(client.iter_messages(entity, min_id=first - 1, reverse=True), cap,
                                        f'in "{name}" after the one you forwarded')
                how = "from the first one you forwarded to the newest"
            elif first != last:
                messages = await gather(
                    client.iter_messages(entity, min_id=first - 1, max_id=last + 1, reverse=True), cap,
                    f'in "{name}" between the ones you forwarded (--exact takes only those)')
                if len(messages) > len(marks):
                    how = f"from the first to the last of the {len(marks)} you forwarded"
            if not onward:
                later = await later_count(client, entity, last)
                if later:
                    amount = f"{LOOK_AHEAD}+" if later > LOOK_AHEAD else str(later)
                    hint = (f'"{name}" has {amount} newer message{"" if later == 1 else "s"} after these. '
                            f"To take them too: tg-pull --again --onward")
        except (ValueError, RPCError):
            messages, how = marks, forwarded + "; the chat itself could not be read"
        if not messages:
            messages = marks
    return entity, messages, how, hint


async def saved_selection(client, *, again: bool = False, onward: bool = False, exact: bool = False,
                          cap: int, now: datetime | None = None):
    state = load_state()
    batch = await saved_batch(client, state, again=again, cap=cap, now=now)
    if not batch:
        raise NothingToPull(f"nothing new in Saved Messages. {FORWARD_HINT} Then run this again. "
                            f"Or name the chat: tg-pull <chat>.")

    me = await client.get_me()
    originals = await locate(client, batch)
    marks: dict = {}
    for original in originals.values():
        marks.setdefault(original.chat_id, []).append(original)

    items, names, sources, hints = [], [], [], []
    loose = Counter()
    done = set()
    for saved in batch:
        original = originals.get(saved.id)
        if original is None:
            item = to_item(saved, client=client, copy=True, me_id=me.id)
            items.append(item)
            if not item.note:
                loose[item.sender] += 1
            continue
        origin = original.chat_id
        if origin in done:
            continue
        done.add(origin)
        name = display(original.chat) or f"chat {origin}"
        entity, messages, how, hint = await marked_range(
            client, name, list({m.id: m for m in marks[origin]}.values()), onward=onward, exact=exact, cap=cap)
        taken = await chat_items(client, entity, messages, origin=origin)
        items += taken
        names.append(name)
        sources.append(f'chat "{name}": {count(len(taken), "message")} ({how})')
        if hint:
            hints.append(hint)

    if len(items) > cap:
        raise UserError(f"more than {cap} messages in all. Raise --max-messages to take them all.")
    if loose:
        total = sum(loose.values())
        sources.append(f"{count(total, 'forwarded message')} exactly as saved "
                       f"(Telegram did not say which chat {'it' if total == 1 else 'they'} came from)")
        names += [sender for sender, _ in loose.most_common() if sender not in names]
    notes = sum(1 for item in items if item.note)
    if notes:
        sources.append(f"{count(notes, 'note')} you typed in Saved Messages")

    title = ", ".join(names[:3]) + (" and others" if len(names) > 3 else "") if names else "your notes"
    slug = slugify(names[0]) if names else "notes"

    def commit() -> None:
        if again:
            return
        fresh = load_state()
        fresh.update(saved_last_id=batch[-1].id, saved_last_batch=[batch[0].id, batch[-1].id])
        save_state(fresh)

    return Selection(title=title, slug=slug, items=items, sources=sources, hints=hints), commit


async def saved_waiting(client) -> list:
    try:
        return await saved_batch(client, load_state(), again=False, cap=10_000)
    except UserError:
        return []
