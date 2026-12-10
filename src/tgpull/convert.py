from telethon import utils
from telethon.extensions import markdown
from telethon.tl import types

from .model import Item, Media, Preview, Reply

KEEP_ENTITIES = (types.MessageEntityTextUrl, types.MessageEntityCode, types.MessageEntityPre)


def display(entity) -> str | None:
    if entity is None:
        return None
    name = utils.get_display_name(entity)
    if not name and getattr(entity, "username", None):
        name = "@" + entity.username
    return name or None


def message_text(message) -> str:
    raw = message.message or ""
    entities = [e for e in (message.entities or []) if isinstance(e, KEEP_ENTITIES)]
    return markdown.unparse(raw, entities) if entities else raw


def message_links(message) -> list[str]:
    links: list[str] = []
    if message.message and message.entities:
        for entity, text in message.get_entities_text():
            if isinstance(entity, types.MessageEntityTextUrl):
                url = entity.url
            elif isinstance(entity, types.MessageEntityUrl):
                url = text if "://" in text else "https://" + text
            else:
                continue
            if url not in links:
                links.append(url)
    preview = message_preview(message)
    if preview and preview.url not in links:
        links.append(preview.url)
    return links


def message_preview(message) -> Preview | None:
    page = message.web_preview
    if not isinstance(page, types.WebPage) or not page.url:
        return None
    return Preview(url=page.url, title=page.title or page.site_name, description=page.description)


def _text_of(value) -> str:
    return getattr(value, "text", value) or ""


def message_media(message, client=None) -> Media | None:
    if message.media is None or isinstance(message.media, types.MessageMediaWebPage):
        return None

    def download(path):
        return client.download_media(message, file=str(path))

    fetch = download if client is not None else None
    file = message.file

    if message.photo:
        return Media("photo", ".jpg", size=file.size if file else None, download=fetch)
    if message.sticker:
        return Media("sticker", note=file.emoji if file else None)
    if message.gif:
        return Media("gif")
    if message.video_note:
        return Media("video_note", ".mp4", size=file.size, duration=file.duration, download=fetch)
    if message.voice:
        return Media("voice", file.ext or ".ogg", size=file.size, duration=file.duration, download=fetch)
    if message.video:
        return Media("video", file.ext or ".mp4", name=file.name, size=file.size,
                     duration=file.duration, download=fetch)
    if message.audio:
        return Media("audio", file.ext or "", name=file.name, size=file.size,
                     duration=file.duration, download=fetch)
    if message.document:
        kind = "image" if (file.mime_type or "").startswith("image/") else "file"
        return Media(kind, file.ext or "", name=file.name, size=file.size, download=fetch)
    if message.poll:
        poll = message.poll.poll
        options = " / ".join(_text_of(answer.text) for answer in poll.answers)
        return Media("poll", note=f"{_text_of(poll.question)} ({options})")
    if message.venue:
        venue = message.venue
        return Media("location", note=", ".join(p for p in (venue.title, venue.address) if p))
    if message.geo:
        geo = message.geo
        return Media("location", note=f"{geo.lat:.5f}, {geo.long:.5f}")
    if message.contact:
        contact = message.contact
        name = " ".join(p for p in (contact.first_name, contact.last_name) if p)
        return Media("contact", note=name or None)
    return Media("other")


def reply_target(message) -> int | None:
    header = message.reply_to
    if not isinstance(header, types.MessageReplyHeader) or header.reply_to_peer_id is not None:
        return None
    if header.forum_topic and header.reply_to_top_id is None:
        return None
    return header.reply_to_msg_id


def forward_name(message) -> str:
    forward = message.forward
    entity = (forward.sender or forward.chat) if forward is not None else None
    name = display(entity) or message.fwd_from.from_name or "a hidden account"
    if message.fwd_from.post_author:
        name += f" ({message.fwd_from.post_author})"
    return name


def snippet_of(message, limit: int = 120) -> str:
    text = " ".join((message.message or "").split())
    if not text:
        media = message_media(message)
        return f"[{media.kind.replace('_', ' ')}]" if media else ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def sender_name(message) -> str:
    name = display(message.sender)
    if name is None and message.post:
        name = display(message.chat)
    if name is None and message.out:
        name = "You"
    if message.post_author:
        name = f"{name or 'channel'} ({message.post_author})"
    return name or "unknown"


def to_item(message, *, client=None, copy: bool = False, me_id: int | None = None,
            known: dict | None = None, origin: int | None = None) -> Item:
    """`copy` is for a message as it sits in Saved Messages: a forward keeps its first sender and
    date, anything else is a note the user typed."""
    known = known or {}
    item = Item(
        id=message.id,
        date=message.date,
        sender="unknown",
        text=message_text(message),
        grouped_id=message.grouped_id,
        media=message_media(message, client),
        links=message_links(message),
        preview=message_preview(message),
        origin=origin,
    )

    if copy:
        if message.fwd_from:
            item.sender = forward_name(message)
            item.date = message.fwd_from.date or message.date
            forward = message.forward
            item.is_you = bool(me_id and forward is not None and forward.sender_id == me_id)
        else:
            item.sender = "You"
            item.is_you = True
            item.note = True
        return item

    item.sender = sender_name(message)
    item.is_you = bool(message.out)
    if message.fwd_from:
        item.forwarded_from = forward_name(message)

    target = reply_target(message)
    if target:
        original = known.get(target)
        header = message.reply_to
        item.reply = Reply(
            id=target,
            sender=sender_name(original) if original is not None else None,
            snippet=snippet_of(original) if original is not None else None,
            quote=header.quote_text if getattr(header, "quote", False) else None,
        )
    return item
