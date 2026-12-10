import asyncio

import pytest
from telethon import utils
from telethon.tl import types

from fake_telegram import ALICE, BOB, GROUP, ME, SUPER, FakeTelegram, at, photo
from tgpull import config, tg
from tgpull.bundle import write_bundle
from tgpull.pick import chat_selection, saved_selection, saved_waiting

SUPER_KEY = utils.get_peer_id(types.PeerChannel(SUPER))


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(config, "STATE_FILE", tmp_path / "config" / "state.json")


def texts(selection) -> list[str]:
    return [item.text for item in selection.items]


def pull_saved(world, tmp_path, *, minute=60, cap=300, **options):
    async def run():
        selection, commit = await saved_selection(world, cap=cap, now=at(minute), **options)
        result = await write_bundle(selection, tmp_path / "inbox", max_file_bytes=50 * 1024 * 1024, fetch_chatgpt=False)
        commit()
        return selection, result.request.read_text()
    return asyncio.run(run())


def pull_chat(world, query, **options):
    return asyncio.run(chat_selection(world, query, cap=options.pop("cap", 300), **options))


def request_chat():
    """Alice asks for five things, you answer in the middle, and Bob's chat goes on at the same time."""
    world = FakeTelegram()
    world.say(ALICE, "old talk", minute=-300)
    first = world.say(ALICE, "Hi, a few remarks on the dashboard", minute=1)
    world.say(BOB, "lunch?", minute=2)
    world.say(ALICE, "1. make the chart purple", minute=3)
    world.say(ALICE, "which chart?", sender=ME, minute=4)
    world.say(BOB, "hello??", minute=5)
    last = world.say(ALICE, "the registrations one", minute=6)
    world.say(ALICE, "and thanks", minute=7)
    return world, first, last


def test_first_and_last_forwarded_take_everything_between(tmp_path):
    world, first, last = request_chat()
    world.note("only the chart, please", minute=50)
    world.forward(first, minute=50)
    world.forward(last, minute=50)

    selection, text = pull_saved(world, tmp_path)

    assert texts(selection) == [
        "only the chart, please",
        "Hi, a few remarks on the dashboard", "1. make the chart purple", "which chart?", "the registrations one",
    ]
    assert selection.title == "Alice Client" and selection.slug == "alice-client"
    assert selection.sources == [
        'chat "Alice Client": 4 messages (from the first to the last of the 2 you forwarded)',
        "1 note you typed in Saved Messages",
    ]
    assert selection.hints == ['"Alice Client" has 1 newer message after these. To take them too: tg-pull --again --onward']
    assert "### 1 · Your note ·" in text
    assert "### 2 · Alice Client ·" in text
    assert "### 4 · You ·" in text
    assert "lunch?" not in text


def test_a_batch_is_taken_once_and_again_repeats_it(tmp_path):
    world, first, last = request_chat()
    world.forward(first, minute=50)
    world.forward(last, minute=50)
    pull_saved(world, tmp_path)

    with pytest.raises(tg.NothingToPull, match="nothing new in Saved Messages"):
        pull_saved(world, tmp_path)

    again, _ = pull_saved(world, tmp_path, again=True)
    assert len(again.items) == 4
    onward, _ = pull_saved(world, tmp_path, again=True, onward=True)
    assert texts(onward)[-1] == "and thanks"
    assert onward.sources == ['chat "Alice Client": 5 messages (from the first one you forwarded to the newest)']
    assert onward.hints == []


def test_one_forwarded_message_is_just_that_one_unless_onward(tmp_path):
    world, first, _ = request_chat()
    world.forward(first, minute=50)

    selection, _ = pull_saved(world, tmp_path)
    assert texts(selection) == ["Hi, a few remarks on the dashboard"]
    assert selection.sources == ['chat "Alice Client": 1 message (the message you forwarded)']
    assert "4 newer messages" in selection.hints[0]

    onward, _ = pull_saved(world, tmp_path, again=True, onward=True)
    assert len(onward.items) == 5


def test_exact_takes_only_the_forwarded_ones(tmp_path):
    world, first, last = request_chat()
    world.forward(first, minute=50)
    world.forward(last, minute=50)
    selection, _ = pull_saved(world, tmp_path, exact=True)
    assert texts(selection) == ["Hi, a few remarks on the dashboard", "the registrations one"]
    assert selection.sources == ['chat "Alice Client": 2 messages (the 2 messages you forwarded)']


def test_supergroup_is_found_even_when_the_session_has_not_seen_it(tmp_path):
    world = FakeTelegram()
    world.say(ALICE, "private talk", minute=0)
    first = world.say(SUPER, "the export button does nothing", sender=BOB, minute=1)
    world.service(SUPER, minute=2)
    world.say(SUPER, "same here", sender=ALICE, minute=3)
    last = world.say(SUPER, "screenshot attached", sender=BOB, minute=4, media=photo())
    world.unknown_channels.add(SUPER_KEY)
    world.forward(first, minute=50)
    world.forward(last, minute=50)

    selection, text = pull_saved(world, tmp_path)

    assert world.dialogs_loaded == 1
    assert [item.sender for item in selection.items] == ["Bob", "Alice Client", "Bob"]
    assert selection.title == "Dashboard project"
    assert "![01.jpg](01.jpg)" in text and "- 01.jpg: photo from message 3" in text


def test_forward_without_an_origin_is_kept_as_saved(tmp_path):
    world, first, last = request_chat()
    world.forward(first, minute=50, with_origin=False)
    world.forward(last, minute=50, with_origin=False)

    selection, text = pull_saved(world, tmp_path)

    assert texts(selection) == ["Hi, a few remarks on the dashboard", "the registrations one"]
    assert [item.sender for item in selection.items] == ["Alice Client", "Alice Client"]
    assert selection.items[0].date == first.date
    assert selection.sources == ["2 forwarded messages exactly as saved (Telegram did not say which chat they came from)"]
    assert selection.title == "Alice Client"


def test_an_origin_that_points_at_another_message_is_not_trusted(tmp_path):
    world, first, _ = request_chat()
    other = world.say(BOB, "unrelated", minute=9)
    world.forward(first, minute=50, saved_from_msg_id=other.id)

    selection, _ = pull_saved(world, tmp_path)
    assert texts(selection) == ["Hi, a few remarks on the dashboard"]
    assert "exactly as saved" in selection.sources[0]


def test_only_the_newest_batch_in_saved_messages_counts(tmp_path):
    world, first, last = request_chat()
    world.note("shopping list", minute=10)
    world.forward(first, minute=45)
    world.forward(last, minute=50)

    selection, _ = pull_saved(world, tmp_path)
    assert "shopping list" not in texts(selection)
    assert len(selection.items) == 4
    assert asyncio.run(saved_waiting(world)) == []


def test_old_saved_messages_are_not_taken(tmp_path):
    world, first, _ = request_chat()
    world.forward(first, minute=50)
    with pytest.raises(tg.NothingToPull):
        pull_saved(world, tmp_path, minute=50 + 25 * 60)


def test_two_chats_in_one_batch_keep_their_own_files(tmp_path):
    world = FakeTelegram()
    in_group = world.say(SUPER, "group shot", sender=BOB, minute=1, media=photo())
    in_private = world.say(ALICE, "private shot", minute=2, media=photo())
    assert in_group.id == in_private.id == 1
    world.forward(in_group, minute=50)
    world.forward(in_private, minute=50)

    selection, text = pull_saved(world, tmp_path)

    assert selection.title == "Dashboard project, Alice Client"
    assert [item.number for item in selection.items] == [1, 2]
    assert "- 01.jpg: photo from message 1\n- 02.jpg: photo from message 2" in text
    folder = (tmp_path / "inbox" / "latest").resolve()
    assert (folder / "01.jpg").read_bytes() != (folder / "02.jpg").read_bytes()


def test_replies_point_at_bundle_numbers(tmp_path):
    world = FakeTelegram()
    before = world.say(GROUP, "an older remark", sender=BOB, minute=0)
    first = world.say(GROUP, "the table is wrong", sender=ALICE, minute=1)
    world.say(GROUP, "agree", sender=BOB, minute=2, reply_to=types.MessageReplyHeader(reply_to_msg_id=first.id))
    last = world.say(GROUP, "and this too", sender=ALICE, minute=3,
                     reply_to=types.MessageReplyHeader(reply_to_msg_id=before.id))
    world.forward(first, minute=50)
    world.forward(last, minute=50)

    _, text = pull_saved(world, tmp_path)
    assert '↪ Reply to 1 (Alice Client): "the table is wrong"' in text
    assert '↪ Reply to an earlier message (Bob): "an older remark"' in text


def test_topic_chats_are_not_filled(tmp_path):
    world = FakeTelegram()
    topic = types.MessageReplyHeader(forum_topic=True, reply_to_msg_id=1)
    first = world.say(SUPER, "in topic A", sender=BOB, minute=1, reply_to=topic)
    world.say(SUPER, "in topic B", sender=ALICE, minute=2)
    last = world.say(SUPER, "in topic A again", sender=BOB, minute=3, reply_to=topic)
    world.forward(first, minute=50)
    world.forward(last, minute=50)

    selection, _ = pull_saved(world, tmp_path)
    assert texts(selection) == ["in topic A", "in topic A again"]
    assert "this chat has topics" in selection.sources[0]


def test_half_forwarded_album_is_completed(tmp_path):
    world = FakeTelegram()
    world.say(ALICE, "", minute=1, media=photo(), grouped_id=7)
    middle = world.say(ALICE, "three screenshots", minute=1, media=photo(), grouped_id=7)
    world.say(ALICE, "", minute=1, media=photo(), grouped_id=7)
    world.say(ALICE, "separate", minute=2)
    world.forward(middle, minute=50)

    selection, text = pull_saved(world, tmp_path)
    assert len(selection.items) == 3
    assert "### 1–3 · Alice Client ·" in text


def test_too_many_between_says_what_to_do(tmp_path):
    world = FakeTelegram()
    messages = [world.say(ALICE, f"m{n}", minute=n) for n in range(12)]
    world.forward(messages[0], minute=50)
    world.forward(messages[-1], minute=50)
    with pytest.raises(tg.UserError, match="--exact takes only those"):
        pull_saved(world, tmp_path, cap=10)


def test_chat_default_is_their_last_turn_even_after_your_reply():
    world = FakeTelegram()
    world.say(ALICE, "old request", minute=-600)
    world.say(ALICE, "done", sender=ME, minute=-590)
    world.say(ALICE, "new: fix the totals", minute=1)
    world.service(ALICE, minute=2)
    world.say(ALICE, "and the footer", minute=3)
    world.say(ALICE, "ok, on it", sender=ME, minute=4)

    selection = pull_chat(world, "alice")
    assert texts(selection) == ["new: fix the totals", "and the footer", "ok, on it"]
    assert selection.sources[0].startswith('chat "Alice Client": 3 messages (messages since yours of ')
    assert selection.items[-1].sender == "You" and selection.items[-1].is_you


def test_chat_ranges():
    world, first, last = request_chat()

    assert texts(pull_chat(world, "Alice Client", last=2)) == ["the registrations one", "and thanks"]
    assert texts(pull_chat(world, "@alice_c", words="CHART PURPLE"))[0] == "1. make the chart purple"
    assert len(pull_chat(world, "alice", words="chart purple").items) == 4
    assert texts(pull_chat(world, str(ALICE), since=at(5))) == ["the registrations one", "and thanks"]
    assert texts(pull_chat(world, "alice", since=at(0), until=at(3.5))) == [
        "Hi, a few remarks on the dashboard", "1. make the chart purple"]

    with pytest.raises(tg.UserError, match='no message with "nothing like this"'):
        pull_chat(world, "alice", words="nothing like this")
    with pytest.raises(tg.NothingToPull, match="no unread"):
        pull_chat(world, "alice", unread=True)

    world.read_upto[ALICE] = last.id - 1
    assert texts(pull_chat(world, "alice", unread=True)) == ["the registrations one", "and thanks"]


def test_service_messages_do_not_eat_the_limit():
    world = FakeTelegram()
    first = world.say(ALICE, "start", minute=1)
    for minute in range(2, 8):
        world.service(ALICE, minute=minute)
    world.say(ALICE, "end", minute=9)
    world.read_upto[ALICE] = first.id - 1
    assert texts(pull_chat(world, "alice", unread=True, cap=3)) == ["start", "end"]


def test_chat_names():
    world, _, _ = request_chat()
    world.say(GROUP, "hi", sender=BOB, minute=8)
    world.say(SUPER, "hi", sender=BOB, minute=8)

    assert pull_chat(world, "bob", last=1).title == "Bob"
    assert pull_chat(world, "shop", last=1).title == "Shop team"
    assert pull_chat(world, "project", last=1).title == "Dashboard project"
    with pytest.raises(tg.UserError, match="no chat matches"):
        pull_chat(world, "nobody", last=1)
    with pytest.raises(tg.UserError, match="several chats match"):
        pull_chat(world, "o", last=1)
