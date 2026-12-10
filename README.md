# tg-pull

Hand a client's Telegram request to your AI agent without copying anything.

```
~/tg-inbox/2026-12-10_1140_alice/
  request.md        messages in order: who, when, text, replies, links
  01.jpg 02.jpg     screenshots at full size
  03-bug.mp4        videos, plus 03-bug-frame1.jpg … so the agent can see them
  chatgpt-1.md      the text of each shared ChatGPT chat
```

`~/tg-inbox/latest` always points at the newest folder.

## Use

### Mark the request in Telegram

1. Select the **first** and the **last** message of the request and forward them to
   **Saved Messages**.
2. Type `/tg` in Claude Code, or run `tg-pull` in a terminal.

You get those two messages and everything between them, read from the chat itself, so
replies, albums and your own answers are all there.

| You forward | You get |
|---|---|
| the first and the last message | everything from the first to the last |
| one message | that message. `/tg onward` goes on from it to the newest message in the chat |
| any selection | everything from its first to its last. `tg-pull --exact` takes only the selected ones |
| a note typed in the forward box | included as "Your note" |

Each run takes your newest batch in Saved Messages: what you saved within about ten
minutes of each other during the last day. A batch is taken once. `/tg again` repeats
the previous pull, and `/tg again onward` extends it to the end of the chat.

### Or name the chat

```sh
tg-pull alice                  # what they wrote last, back to your message before it
tg-pull alice --last 20
tg-pull alice --since 14:30    # also 2h, 1d, today, yesterday, 2026-12-10, "2026-12-10 01:50"
tg-pull alice --from "totals"  # from the newest message containing those words
tg-pull alice --unread         # they stay unread
tg-pull chats                  # recent chats; tg-pull chats ali to search
```

Part of the name is enough. If several chats match, it lists them with ids to pick from.
In Claude Code: `/tg alice`, `/tg alice last 20`, `/tg alice since 14:30`.

With no range, `tg-pull alice` still finds the request after you answered "ok": it takes
their last run of messages plus whatever came after.

### Options

| Option | Meaning |
|---|---|
| `--max-file-mb 50` | skip bigger files (they are listed, not downloaded) |
| `--max-messages 300` | refuse bigger selections |
| `--no-chatgpt` | don't open ChatGPT links |
| `--out DIR` | where folders go (default `~/tg-inbox`, or `$TGPULL_INBOX`) |

`tg-pull status` shows the account, what waits in Saved Messages and the latest folder.

## Install

Needs [uv](https://docs.astral.sh/uv/) and Google Chrome (used headless to read shared
ChatGPT chats). ffmpeg is optional and turns videos into frames.

```sh
git clone git@github.com:jamwujustyle/tgpull.git ~/Desktop/tgpull
uv tool install --editable ~/Desktop/tgpull
ln -s ~/Desktop/tgpull/skill/tg ~/.claude/skills/tg   # the /tg command in Claude Code
```

After pulling an update that changes dependencies, run
`uv tool install --editable --force ~/Desktop/tgpull` again.

## Log in (one time)

```sh
tg-pull login
```

It shows a QR code. On your phone, open Telegram → Settings → Devices →
**Link Desktop Device** and scan it. The code changes every 30 seconds or so; scan the
one on screen. If your account has two-step verification, it asks for that password
next. That's all.

The session appears in Telegram under Settings → Devices with the device name "tg-pull"
and can be ended there or with `tg-pull logout`.

### App keys

Every Telegram app identifies itself with a pair of app keys. So that login needs no
setup, tg-pull uses Telegram Desktop's published keys by default. Telegram's rules ask
each app to register its own, so there is a small chance it ends such a session or
restricts the account.

To use your own keys instead:

```sh
tg-pull login --own-keys
```

It asks for an `api_id` and `api_hash`. Get them at <https://my.telegram.org>: log in,
open **API development tools**, create an app (any title and short name, platform
Desktop). It ends the current session and logs in again with your keys.

If you can't scan a QR code, `tg-pull login --phone` asks for your phone number and the
code Telegram sends you instead.

## Privacy

- tg-pull only reads. It never sends, edits or deletes anything, and reading a chat
  does not mark it as read.
- `~/.config/tgpull/` holds the position in Saved Messages, the Telegram session and
  your own app keys if you set them. The session file gives full access to your Telegram account: it is
  readable only by you. Never commit or share it.
- Pulled folders contain your clients' messages and screenshots. They stay on this
  computer under `~/tg-inbox` and are readable only by you.
- Shared ChatGPT links are opened in headless Chrome without your ChatGPT login.

## Limits

- Voice messages are saved but not transcribed.
- Stickers, GIFs, polls and locations are described, not downloaded.
- In a group with topics, a pull from Saved Messages takes only the forwarded messages,
  because "between" would mix the topics.
- If Telegram doesn't record where a forwarded message came from, the forwarded copies
  are used as they are, without the messages between them. The output says so.
- ChatGPT changes its page layout from time to time. If the chat can't be read message
  by message, the page text is saved instead.

## Development

```sh
uv sync
uv run pytest
```

The tests run against a stand-in for Telegram (`tests/fake_telegram.py`) that follows the
same id and range rules, and the ChatGPT reader is tested in real headless Chrome on
local pages.
