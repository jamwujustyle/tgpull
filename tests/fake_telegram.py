"""A small stand-in for Telegram that follows the rules tg-pull relies on.

Private chats, small groups and Saved Messages share one run of message ids; each supergroup or
channel has its own. `min_id` and `max_id` are exclusive, as in Telethon. The messages are real
Telethon objects.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from telethon import utils
from telethon.tl import types
from telethon.tl.custom.message import Message

ME = 999
ALICE, BOB, GROUP, SUPER = 101, 102, 500, 700
T0 = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


class FakeTelegram:
    def __init__(self):
        self._self_id = ME
        self._mb_entity_cache = {}
        self.entities = {
            ME: types.User(id=ME, first_name="Me", is_self=True, access_hash=1),
            ALICE: types.User(id=ALICE, first_name="Alice", last_name="Client", username="alice_c", access_hash=1),
            BOB: types.User(id=BOB, first_name="Bob", access_hash=1),
            -GROUP: types.Chat(id=GROUP, title="Shop team", photo=None, participants_count=3, date=T0, version=1),
            utils.get_peer_id(types.PeerChannel(SUPER)): types.Channel(
                id=SUPER, title="Dashboard project", photo=None, date=T0, megagroup=True, access_hash=1),
        }
        self.chats: dict[int, list] = {}
        self.box_id = 0
        self.channel_ids: dict[int, int] = {}
        self.unknown_channels: set[int] = set()
        self.dialogs_loaded = 0
        self.read_upto: dict[int, int] = {}

    # ---- building history

    def _add(self, peer, **fields):
        key = utils.get_peer_id(peer)
        if isinstance(peer, types.PeerChannel):
            self.channel_ids[key] = message_id = self.channel_ids.get(key, 0) + 1
        else:
            self.box_id = message_id = self.box_id + 1
        message = Message(id=message_id, peer_id=peer, **fields)
        message._finish_init(self, self.entities, None)
        self.chats.setdefault(key, []).append(message)
        return message

    def say(self, chat: int, text: str = "", *, sender: int | None = None, minute: float = 0, **fields):
        """A message in a chat. `sender` is ME for your own; in a private chat it defaults to the other person."""
        if chat in (ALICE, BOB):
            peer, out = types.PeerUser(chat), sender == ME
            from_id = None
        else:
            peer = types.PeerChat(chat) if chat == GROUP else types.PeerChannel(chat)
            out = sender == ME
            from_id = types.PeerUser(sender or ALICE)
        return self._add(peer, date=at(minute), message=text, out=out, from_id=from_id, **fields)

    def service(self, chat: int, minute: float = 0):
        peer = types.PeerUser(chat) if chat in (ALICE, BOB) else types.PeerChannel(chat)
        key = utils.get_peer_id(peer)
        if isinstance(peer, types.PeerChannel):
            self.channel_ids[key] = message_id = self.channel_ids.get(key, 0) + 1
        else:
            self.box_id = message_id = self.box_id + 1
        message = types.MessageService(id=message_id, peer_id=peer, date=at(minute),
                                       action=types.MessageActionPinMessage())
        message._finish_init(self, self.entities, None)
        self.chats.setdefault(key, []).append(message)
        return message

    def forward(self, original, minute: float, *, with_origin: bool = True, **header):
        """Forward a message to Saved Messages, the way Telegram records it there."""
        if original.fwd_from:
            first_sender, first_date = original.fwd_from.from_id, original.fwd_from.date
        else:
            sender = ME if original.out else original.sender_id
            first_sender, first_date = types.PeerUser(sender), original.date
        fields = dict(date=first_date, from_id=first_sender)
        if with_origin:
            fields.update(saved_from_peer=original.peer_id, saved_from_msg_id=original.id, saved_out=original.out)
        fields.update(header)
        return self._add(
            types.PeerUser(ME), date=at(minute), message=original.message, media=original.media,
            entities=original.entities, grouped_id=original.grouped_id,
            fwd_from=types.MessageFwdHeader(**fields),
        )

    def note(self, text: str, minute: float):
        return self._add(types.PeerUser(ME), date=at(minute), message=text, out=True)

    # ---- what tg-pull calls

    def _key(self, entity) -> int:
        if entity == "me":
            return ME
        if isinstance(entity, int):
            return entity
        key = utils.get_peer_id(entity)
        if key in self.unknown_channels and not self.dialogs_loaded:
            raise ValueError(f"Could not find the input entity for {entity}")
        return key

    def _in_box(self, message_id: int):
        for key, messages in self.chats.items():
            if key not in self.channel_ids:
                for message in messages:
                    if message.id == message_id:
                        return message
        return None

    async def iter_messages(self, entity, limit=None, *, min_id=0, max_id=0, reverse=False, offset_date=None):
        messages = [m for m in self.chats.get(self._key(entity), []) if m.id > min_id]
        if max_id:
            messages = [m for m in messages if m.id < max_id]
        if offset_date:
            messages = [m for m in messages if m.date < offset_date]
        messages.sort(key=lambda m: m.id, reverse=not reverse)
        for message in messages[:limit]:
            yield message

    async def get_messages(self, entity, limit=1, *, ids=None, **kwargs):
        if ids is None:
            return [m async for m in self.iter_messages(entity, limit, **kwargs)]
        if entity is None:
            return [self._in_box(i) for i in ids]
        key = self._key(entity)
        if key in self.channel_ids:
            by_id = {m.id: m for m in self.chats[key]}
            return [by_id.get(i) for i in ids]
        found = [self._in_box(i) for i in ids]
        return [m if m is not None and utils.get_peer_id(m.peer_id) == key else None for m in found]

    async def get_dialogs(self, limit=None):
        self.dialogs_loaded += 1
        return []

    async def iter_dialogs(self, limit=None):
        keys = sorted((k for k in self.chats if k != ME), key=lambda k: max(m.date for m in self.chats[k]), reverse=True)
        for key in keys[:limit]:
            entity = self.entities[key]
            last_read = self.read_upto.get(key)
            unread = 0 if last_read is None else sum(1 for m in self.chats[key] if m.id > last_read and not m.out)
            newest = max(m.id for m in self.chats[key])
            yield SimpleNamespace(
                id=key, name=utils.get_display_name(entity), entity=entity, unread_count=unread,
                dialog=SimpleNamespace(read_inbox_max_id=newest if last_read is None else last_read),
            )

    async def get_me(self):
        return self.entities[ME]

    async def download_media(self, message, file):
        with open(file, "wb") as handle:
            handle.write(f"media of {message.id} in {utils.get_peer_id(message.peer_id)}".encode())
        return file


def photo(size: int = 154_000):
    picture = types.Photo(
        id=1, access_hash=2, file_reference=b"", date=T0, dc_id=2,
        sizes=[types.PhotoSize(type="y", w=1280, h=720, size=size)],
    )
    return types.MessageMediaPhoto(photo=picture)
