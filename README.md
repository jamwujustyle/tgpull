# tg-pull

Hand a client's Telegram request to your AI agent in a couple of clicks.

Select the messages in Telegram, forward them to your private **tg-pull inbox**
channel, then run `tg-pull` (or `/tg` in Claude Code). You get a folder the agent can read:

```
~/tg-inbox/2026-12-10_1140_alice/
  request.md        messages in order: sender, time, text, replies, links
  01.jpg 02.jpg     screenshots at full size
  03-bug.mp4        videos, plus 03-bug-frame1.jpg … so the agent can see them
  chatgpt-1.md      the text of each shared ChatGPT chat
```

`~/tg-inbox/latest` always points at the newest folder.

## Install

Needs [uv](https://docs.astral.sh/uv/) and Google Chrome (used headless to read shared
ChatGPT chats). ffmpeg is optional and turns videos into frames.

```sh
git clone git@github.com:jamwujustyle/tgpull.git ~/Desktop/tgpull
uv tool install --editable ~/Desktop/tgpull
ln -s ~/Desktop/tgpull/skill/tg ~/.claude/skills/tg   # the /tg command in Claude Code
```

## Log in (one time)

```sh
tg-pull login
```

1. It asks for an `api_id` and `api_hash`. Get them at <https://my.telegram.org>:
   log in, open **API development tools**, create an app (any title and short name,
   platform Desktop).
2. It shows a QR code. On your phone, open Telegram → Settings → Devices →
   **Link Desktop Device** and scan it. The code changes every 30 seconds or so; scan
   the one on screen. If your account has two-step verification, it asks for that
   password next.
3. It creates a private channel called **tg-pull inbox**, which only you can see.

If you can't scan, `tg-pull login --phone` asks for your phone number and the code
Telegram sends you instead.

The session appears in Telegram under Settings → Devices as "tg-pull" and can be ended
there or with `tg-pull logout`.

## Use

In Telegram Desktop:

1. Right-click the first message → **Select**, then click the other messages.
2. Click **Forward** and pick **tg-pull inbox**. Keep sender names shown so the bundle
   says who wrote what. You can type a note in the forward box, and it is included as
   "Your note".
3. In Claude Code type `/tg` (optionally followed by what to do, e.g. `/tg implement it`).
   In a terminal or another agent, run `tg-pull` and open the path it prints.

Each run takes what arrived in the inbox since the previous run. `tg-pull --again`
repeats the last batch.

### Without forwarding

```sh
tg-pull chat goblin --unread          # unread messages (they stay unread)
tg-pull chat goblin --last 20
tg-pull chat goblin --since 01:50     # also 2h, 1d, 2026-12-10, "2026-12-10 01:50"
tg-pull chats goblin                  # find a chat's exact name or id
```

In Claude Code: `/tg goblin unread`, `/tg goblin last 20`.

### Options

| Option | Meaning |
|---|---|
| `--max-file-mb 50` | skip bigger files (they are listed, not downloaded) |
| `--max-messages 300` | refuse bigger selections |
| `--no-chatgpt` | don't open ChatGPT links |
| `--out DIR` | where folders go (default `~/tg-inbox`, or `$TGPULL_INBOX`) |
| `--peek` | inbox: don't mark the messages as pulled |

`tg-pull status` shows the account, how many messages wait in the inbox, and the latest folder.

## Privacy

- `~/.config/tgpull/` holds the API keys, the inbox position and the Telegram session.
  The session file gives full access to your Telegram account: it is created readable
  only by you. Never commit or share it.
- tg-pull only reads messages. The one thing it writes is creating the inbox channel.
  Reading a chat with `--unread` does not mark it as read.
- Pulled folders contain your clients' messages and screenshots. They stay on this
  computer under `~/tg-inbox` and are readable only by you.
- Shared ChatGPT links are opened in headless Chrome without your ChatGPT login.

## Limits

- Voice messages are saved but not transcribed.
- Stickers, GIFs, polls and locations are described, not downloaded.
- Forwarded messages don't carry reply context. Use `tg-pull chat` if replies matter.
- ChatGPT changes its page layout from time to time. If a chat can't be read, the
  bundle says so and keeps the link.

## Development

```sh
uv sync
uv run pytest
```
