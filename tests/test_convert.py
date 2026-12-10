from datetime import datetime, timezone
from types import SimpleNamespace

from telethon.tl import types
from telethon.tl.custom.message import Message

from tgpull.convert import reply_target, to_item

ME = 999
CLIENT = SimpleNamespace(_self_id=ME, _mb_entity_cache={})
WHEN = datetime(2026, 12, 9, 20, 52, tzinfo=timezone.utc)
ALICE = types.User(id=101, first_name="Alice", last_name="Client")
BOB = types.User(id=102, first_name="Bob")
ENTITIES = {101: ALICE, 102: BOB}


def make(message_id, text="", *, peer=None, from_id=None, media=None, entities=None,
         fwd_from=None, reply_to=None, grouped_id=None, out=False, post=False):
    message = Message(
        id=message_id,
        peer_id=peer or types.PeerChat(chat_id=500),
        date=WHEN,
        message=text,
        from_id=from_id,
        media=media,
        entities=entities,
        fwd_from=fwd_from,
        reply_to=reply_to,
        grouped_id=grouped_id,
        out=out,
        post=post,
    )
    message._finish_init(CLIENT, ENTITIES, None)
    return message


def photo_media():
    photo = types.Photo(
        id=1, access_hash=2, file_reference=b"", date=WHEN, dc_id=2,
        sizes=[types.PhotoSize(type="y", w=1280, h=720, size=154000)],
    )
    return types.MessageMediaPhoto(photo=photo)


def document_media(mime, attributes, size=4000):
    document = types.Document(
        id=3, access_hash=4, file_reference=b"", date=WHEN, mime_type=mime,
        size=size, dc_id=2, attributes=attributes,
    )
    return types.MessageMediaDocument(document=document)


def test_chat_photo_with_caption_and_links():
    text = "Цвет регистраций — фиолетовый, see docs and https://chatgpt.com/share/abc-1"
    entities = [
        types.MessageEntityTextUrl(offset=text.index("docs"), length=4, url="https://example.com/spec"),
        types.MessageEntityUrl(offset=text.index("https"), length=len("https://chatgpt.com/share/abc-1")),
    ]
    message = make(10, text, from_id=types.PeerUser(101), media=photo_media(), entities=entities)
    item = to_item(message)

    assert item.sender == "Alice Client"
    assert not item.is_you
    assert item.media.kind == "photo"
    assert item.media.size == 154000
    assert "[docs](https://example.com/spec)" in item.text
    assert item.links == ["https://example.com/spec", "https://chatgpt.com/share/abc-1"]


def test_reply_uses_known_message():
    original = make(5, "Old remark about the CAP table", from_id=types.PeerUser(102))
    reply = make(11, "Do this too", from_id=types.PeerUser(101),
                 reply_to=types.MessageReplyHeader(reply_to_msg_id=5))
    item = to_item(reply, known={5: original})
    assert item.reply.id == 5
    assert item.reply.sender == "Bob"
    assert item.reply.snippet == "Old remark about the CAP table"


def test_forum_topic_membership_is_not_a_reply():
    in_topic = make(12, "hi", from_id=types.PeerUser(101),
                    reply_to=types.MessageReplyHeader(forum_topic=True, reply_to_msg_id=3))
    assert reply_target(in_topic) is None
    answer = make(13, "hi", from_id=types.PeerUser(101),
                  reply_to=types.MessageReplyHeader(forum_topic=True, reply_to_msg_id=12, reply_to_top_id=3))
    assert reply_target(answer) == 12


def test_saved_forward_keeps_original_sender_and_date():
    original_date = datetime(2026, 12, 9, 20, 52, tzinfo=timezone.utc)
    message = make(
        40, "Сравнение с предыдущим днём", peer=types.PeerChannel(channel_id=777), post=True, out=True,
        fwd_from=types.MessageFwdHeader(date=original_date, from_id=types.PeerUser(101)),
        grouped_id=55,
    )
    item = to_item(message, copy=True, me_id=ME)
    assert item.sender == "Alice Client"
    assert item.date == original_date
    assert not item.note
    assert item.grouped_id == 55


def test_saved_hidden_sender_and_own_note():
    hidden = make(41, "x", peer=types.PeerChannel(channel_id=777), post=True,
                  fwd_from=types.MessageFwdHeader(date=WHEN, from_name="Client Manager"))
    assert to_item(hidden, copy=True, me_id=ME).sender == "Client Manager"

    note = make(42, "only the chart part", peer=types.PeerChannel(channel_id=777), post=True, out=True)
    item = to_item(note, copy=True, me_id=ME)
    assert item.note and item.is_you and item.sender == "You"


def test_media_kinds():
    video = make(20, media=document_media("video/mp4", [
        types.DocumentAttributeVideo(duration=34, w=1280, h=720),
        types.DocumentAttributeFilename(file_name="bug.mp4"),
    ], size=4_300_000))
    voice = make(21, media=document_media("audio/ogg", [
        types.DocumentAttributeAudio(duration=12, voice=True),
    ]))
    shot = make(22, media=document_media("image/png", [
        types.DocumentAttributeFilename(file_name="screen 1.png"),
    ]))
    spec = make(23, media=document_media("application/pdf", [
        types.DocumentAttributeFilename(file_name="spec.pdf"),
    ]))

    assert (to_item(video).media.kind, to_item(video).media.duration, to_item(video).media.name) == ("video", 34, "bug.mp4")
    assert to_item(voice).media.kind == "voice"
    assert (to_item(shot).media.kind, to_item(shot).media.name) == ("image", "screen 1.png")
    assert (to_item(spec).media.kind, to_item(spec).media.ext) == ("file", ".pdf")


def test_own_private_message_without_sender_is_you():
    mine = make(30, "ok, on it", peer=types.PeerUser(101), out=True)
    item = to_item(mine)
    assert item.sender == "You" and item.is_you
