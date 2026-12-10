import asyncio
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from tgpull.bundle import group_blocks, write_bundle
from tgpull.chatgpt import ShareResult
from tgpull.model import Item, Media, Preview, Reply, Selection

UTC = timezone.utc
T0 = datetime(2026, 12, 9, 20, 52, tzinfo=UTC)
SHARE = "https://chatgpt.com/share/68fea49c-be90-8000-b7db-da3420e66d56"


def writer(payload: bytes):
    async def download(path):
        path.write_bytes(payload)
        return str(path)
    return download


def at(minutes):
    return T0 + timedelta(minutes=minutes)


async def fake_shares(urls, out_dir):
    results = []
    for index, url in enumerate(urls, 1):
        name = f"chatgpt-{index}.md"
        (out_dir / name).write_text("# ChatGPT chat: Chart colors\n")
        results.append(ShareResult(url=url, file=name, title="Chart colors", messages=4))
    return results


def sample_items(video_download=None):
    return [
        Item(id=40, date=at(0), sender="Alice Client", grouped_id=7,
             media=Media("photo", ".jpg", size=150_000, download=writer(b"jpg1"))),
        Item(id=41, date=at(0), sender="Alice Client", grouped_id=7,
             text="В графике динамика результатов изменить цвет регистраций на фиолетовый",
             media=Media("photo", ".jpg", size=150_000, download=writer(b"jpg2"))),
        Item(id=42, date=at(3), sender="Alice Client",
             text=f"Вот что предложил ChatGPT: {SHARE}", links=[SHARE]),
        Item(id=43, date=at(5), sender="Bob",
             text="see [the spec](https://example.com/spec)", links=["https://example.com/spec"],
             preview=Preview(url="https://example.com/spec", title="Spec", description="CAP table rules"),
             reply=Reply(id=30, sender="Alice Client", snippet="old remark")),
        Item(id=48, date=at(5), sender="You", is_you=True, origin=1, text="which chart?"),
        Item(id=49, date=at(5), sender="Bob", origin=1, text="the first one",
             reply=Reply(id=48, sender="You", snippet="which chart?")),
        Item(id=44, date=at(6), sender="Bob",
             media=Media("file", ".zip", name="huge dump.zip", size=900 * 1024 * 1024, download=writer(b"zip"))),
        Item(id=45, date=at(7), sender="Bob", media=Media("sticker", note="👍")),
        Item(id=46, date=at(8), sender="You", note=True, is_you=True, text="только график, CAP не трогать"),
        *( [Item(id=47, date=at(9), sender="Bob", media=Media("video", ".mp4", name="bug.mp4", size=50_000,
                                                             duration=6, download=video_download))]
           if video_download else [] ),
    ]


def build(tmp_path, items, **kwargs):
    selection = Selection(title="Alice Client, Bob", slug="alice-client", items=items,
                          sources=['chat "Alice Client": 9 messages', "1 note you typed in Saved Messages"])
    now = datetime(2026, 12, 10, 11, 40).astimezone()
    return asyncio.run(write_bundle(selection, tmp_path / "inbox", max_file_bytes=50 * 1024 * 1024,
                                    share_fetcher=fake_shares, now=now, **kwargs))


def test_album_grouping():
    blocks = group_blocks(sample_items())
    assert [[i.id for i in b] for b in blocks][:2] == [[40, 41], [42]]


def test_bundle_markdown_and_files(tmp_path):
    result = build(tmp_path, sample_items())
    folder = result.request.parent
    text = result.request.read_text()

    assert folder.name == "2026-12-10_1140_alice-client"
    assert (tmp_path / "inbox" / "latest").resolve() == folder
    assert (folder / "01.jpg").read_bytes() == b"jpg1"
    assert (folder / "02.jpg").read_bytes() == b"jpg2"
    assert not list(folder.glob("*.zip"))

    assert "# Telegram: Alice Client, Bob\n\n- Source: chat \"Alice Client\": 9 messages\n- Source: 1 note" in text
    assert "### 1–2 · Alice Client ·" in text
    assert "### 5 · You ·" in text
    assert text.index("![01.jpg](01.jpg)") < text.index("![02.jpg](02.jpg)") < text.index("В графике")
    assert 'ChatGPT chat "Chart colors": [chatgpt-1.md](chatgpt-1.md), 4 messages' in text
    assert '↪ Reply to an earlier message (Alice Client): "old remark"' in text
    assert '↪ Reply to 5 (You): "which chart?"' in text
    assert "Link preview (https://example.com/spec): Spec — CAP table rules" in text
    assert "huge dump.zip (not downloaded: 900.0 MB is over the 50.0 MB limit" in text
    assert "[sticker: 👍]" in text
    assert "### 9 · Your note ·" in text
    assert "- Attachments: 2 images, 1 other file, 1 ChatGPT chat" in text
    assert "## Files\n\n- 01.jpg: photo from message 1\n- 02.jpg: photo from message 2\n- chatgpt-1.md: ChatGPT chat" in text
    assert "## Links\n\n- https://example.com/spec (message 4)" in text
    assert SHARE not in text.split("## Links")[1]

    assert result.images == 2 and result.chatgpt == 1
    assert any(p.startswith("message 7:") for p in result.problems)


def test_no_chatgpt_flag(tmp_path):
    result = build(tmp_path, sample_items(), fetch_chatgpt=False)
    assert "could not read it (skipped (--no-chatgpt))" in result.request.read_text()
    assert result.chatgpt == 0


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_video_frames(tmp_path):
    source = tmp_path / "source.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=10",
                    "-pix_fmt", "yuv420p", str(source)], check=True)

    async def copy_video(path):
        shutil.copy(source, path)

    result = build(tmp_path, sample_items(video_download=copy_video))
    folder = result.request.parent
    text = result.request.read_text()
    assert (folder / "04-bug.mp4").exists()
    frames = sorted(p.name for p in folder.glob("04-bug-frame*.jpg"))
    assert frames == ["04-bug-frame1.jpg", "04-bug-frame2.jpg"]
    assert "[video, 0:06, 49 KB] [04-bug.mp4](04-bug.mp4)\nFrames from the video:\n![04-bug-frame1.jpg]" in text
