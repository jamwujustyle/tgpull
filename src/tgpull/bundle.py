import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable

from .chatgpt import ShareResult, fetch_shares, find_share_links
from .model import IMAGE_KINDS, VIDEO_KINDS, Item, Selection, number_items

ShareFetcher = Callable[[list[str], Path], Awaitable[list[ShareResult]]]

DOWNLOADABLE = IMAGE_KINDS | VIDEO_KINDS | {"voice", "audio", "file"}
LABELS = {
    "photo": "photo", "image": "image", "video": "video", "video_note": "round video",
    "voice": "voice message", "audio": "audio", "file": "file", "sticker": "sticker",
    "gif": "GIF", "poll": "poll", "location": "location", "contact": "contact", "other": "attachment",
}


@dataclass
class SavedMedia:
    file: str | None = None
    frames: list[str] = field(default_factory=list)
    skipped: str | None = None


@dataclass
class BundleResult:
    request: Path
    messages: int
    images: int
    videos: int
    files: int
    chatgpt: int
    problems: list[str]


def _log(text: str) -> None:
    print(text, file=sys.stderr)


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^\w]+", "-", text.casefold()).strip("-_")
    return slug[:limit].strip("-_") or "telegram"


def safe_name(name: str) -> str:
    return re.sub(r"[^\w.\-]+", "_", name).strip("._")[:80] or "file"


def human_size(size: int | None) -> str:
    if not size:
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return ""


def clock(seconds: float | None) -> str:
    if not seconds:
        return ""
    total = int(round(seconds))
    return f"{total // 60}:{total % 60:02d}"


def local_stamp(moment: datetime) -> str:
    return moment.astimezone().strftime("%d %b %H:%M")


def utc_offset_label(moment: datetime) -> str:
    raw = moment.astimezone().strftime("%z")
    return f"UTC{raw[:3]}:{raw[3:]}" if raw else "local time"


def make_bundle_dir(root: Path, slug: str, now: datetime) -> Path:
    if not root.exists():
        root.mkdir(parents=True, mode=0o700)
    base = f"{now.strftime('%Y-%m-%d_%H%M')}_{slug}"
    path = root / base
    counter = 2
    while path.exists():
        path = root / f"{base}-{counter}"
        counter += 1
    path.mkdir(mode=0o700)
    return path


def point_latest(root: Path, target: Path) -> None:
    link = root / "latest"
    tmp = root / ".latest.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(target.name)
    os.replace(tmp, link)


def group_blocks(items: list[Item]) -> list[list[Item]]:
    blocks: list[list[Item]] = []
    for item in items:
        if blocks and item.grouped_id and blocks[-1][-1].grouped_id == item.grouped_id:
            blocks[-1].append(item)
        else:
            blocks.append([item])
    return blocks


def media_file_name(item: Item, index: int) -> str:
    media = item.media
    prefix = f"{index:02d}"
    if media.kind == "photo":
        return f"{prefix}.jpg"
    if media.kind == "voice":
        return f"{prefix}-voice{media.ext or '.ogg'}"
    if media.kind == "video_note":
        return f"{prefix}-round{media.ext or '.mp4'}"
    if media.name:
        return f"{prefix}-{safe_name(media.name)}"
    return f"{prefix}{media.ext or '.bin'}"


def extract_frames(video: Path, duration: float | None) -> list[str]:
    if not shutil.which("ffmpeg"):
        return []
    if not duration and shutil.which("ffprobe"):
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, timeout=60,
        )
        try:
            duration = float(probe.stdout.strip())
        except ValueError:
            duration = None
    count = min(8, max(2, round(duration / 5))) if duration and duration > 2 else 1
    times = [duration * (i + 0.5) / count for i in range(count)] if duration else [0.0]
    frames = []
    for number, moment in enumerate(times, 1):
        out = video.with_name(f"{video.stem}-frame{number}.jpg")
        done = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{moment:.2f}", "-i", str(video),
             "-frames:v", "1", "-vf", "scale='min(1600,iw)':-2", str(out)],
            capture_output=True, timeout=120,
        )
        if done.returncode == 0 and out.exists():
            frames.append(out.name)
    return frames


async def save_media(item: Item, out_dir: Path, index: int, max_bytes: int) -> SavedMedia:
    media = item.media
    if media.size and media.size > max_bytes:
        limit = human_size(max_bytes)
        return SavedMedia(skipped=f"not downloaded: {human_size(media.size)} is over the {limit} limit, see --max-file-mb")
    if media.download is None:
        return SavedMedia(skipped="not downloadable")
    name = media_file_name(item, index)
    try:
        await media.download(out_dir / name)
    except Exception as exc:
        return SavedMedia(skipped=f"download failed ({type(exc).__name__})")
    if not (out_dir / name).exists():
        return SavedMedia(skipped="download failed")
    saved = SavedMedia(file=name)
    if media.kind in VIDEO_KINDS:
        try:
            saved.frames = extract_frames(out_dir / name, media.duration)
        except (OSError, subprocess.SubprocessError):
            saved.frames = []
    return saved


def describe_media(item: Item, saved: SavedMedia | None) -> list[str]:
    media = item.media
    label = LABELS.get(media.kind, media.kind)
    if media.kind in ("sticker", "gif", "poll", "location", "contact", "other"):
        return [f"[{label}{': ' + media.note if media.note else ''}]"]
    if saved and saved.file and media.kind in IMAGE_KINDS:
        return [f"![{saved.file}]({saved.file})"]

    facts = [label]
    if media.duration:
        facts.append(clock(media.duration))
    if media.size:
        facts.append(human_size(media.size))
    head = f"[{', '.join(facts)}]"
    if saved and saved.file:
        line = f"{head} [{saved.file}]({saved.file})"
        if media.kind == "voice":
            line += " (not transcribed)"
        lines = [line]
        if saved.frames:
            lines.append("Frames from the video:")
            lines += [f"![{frame}]({frame})" for frame in saved.frames]
        return lines
    reason = saved.skipped if saved else "not downloaded"
    return [f"{head} {media.name or ''} ({reason})".replace("  ", " ")]


def item_share_links(item: Item) -> list[str]:
    texts = [item.text, *item.links]
    if item.preview:
        texts.append(item.preview.url)
    return find_share_links(texts)


def render_block(block: list[Item], saved: dict[int, SavedMedia], shares: dict[str, ShareResult]) -> list[str]:
    first = block[0]
    numbers = f"{first.number}" if len(block) == 1 else f"{first.number}–{block[-1].number}"
    who = "Your note" if first.note else first.sender + (" (you)" if first.is_you and first.sender != "You" else "")
    lines = [f"### {numbers} · {who} · {local_stamp(first.date)}", ""]

    if first.forwarded_from:
        lines += [f"Forwarded from {first.forwarded_from}", ""]
    if first.reply:
        reply = first.reply
        text = f"↪ Reply to {reply.number}" if reply.number else "↪ Reply to an earlier message"
        if reply.sender:
            text += f" ({reply.sender})"
        if reply.snippet:
            text += f': "{reply.snippet}"'
        lines.append(text)
        if reply.quote:
            lines += [f"> {row}" for row in reply.quote.splitlines()]
        lines.append("")

    for item in block:
        if item.media:
            lines += describe_media(item, saved.get(item.number))
            lines.append("")

    for item in block:
        if item.text.strip():
            lines += [item.text.strip(), ""]

    for item in block:
        for url in item_share_links(item):
            share = shares.get(url)
            if share and share.file:
                title = f' "{share.title}"' if share.title else ""
                lines.append(f"ChatGPT chat{title}: [{share.file}]({share.file}), {share.messages} messages")
            elif share:
                lines.append(f"ChatGPT chat {url}: could not read it ({share.error})")
        preview = item.preview
        if preview and not find_share_links([preview.url]) and (preview.title or preview.description):
            parts = [p for p in (preview.title, (preview.description or "")[:200]) if p]
            lines.append(f"Link preview ({preview.url}): {' — '.join(parts)}")
    if lines[-1] != "":
        lines.append("")
    return lines


def render(selection: Selection, saved: dict[int, SavedMedia], shares: dict[str, ShareResult], now: datetime) -> str:
    items = selection.items
    dates = sorted(item.date for item in items)
    span = local_stamp(dates[0]) if dates[0] == dates[-1] else f"{local_stamp(dates[0])} – {local_stamp(dates[-1])}"

    counts = _counts(items, saved, shares)
    attachment_bits = [f"{n} {word}" for n, word in (
        (counts["images"], "image" if counts["images"] == 1 else "images"),
        (counts["videos"], "video" if counts["videos"] == 1 else "videos"),
        (counts["files"], "other file" if counts["files"] == 1 else "other files"),
        (counts["chatgpt"], "ChatGPT chat" if counts["chatgpt"] == 1 else "ChatGPT chats"),
    ) if n]

    lines = [
        f"# Telegram: {selection.title}",
        "",
        *[f"- Source: {source}" for source in selection.sources],
        f"- Messages: {len(items)}, {span} ({utc_offset_label(dates[0])})",
        f"- Attachments: {', '.join(attachment_bits) or 'none'}",
        f"- Pulled: {now.strftime('%Y-%m-%d %H:%M')}",
        "",
    ]
    if counts["images"] or counts["frames"]:
        lines += ["Open every image listed under Files: the screenshots are part of the request.", ""]
    lines += ["## Messages", ""]
    for block in group_blocks(items):
        lines += render_block(block, saved, shares)

    file_rows = []
    for item in items:
        entry = saved.get(item.number)
        if not entry or not entry.file:
            continue
        file_rows.append(f"- {entry.file}: {LABELS.get(item.media.kind, item.media.kind)} from message {item.number}")
        file_rows += [f"- {frame}: frame of {entry.file}" for frame in entry.frames]
    for share in shares.values():
        if share.file:
            file_rows.append(f"- {share.file}: ChatGPT chat {share.url}")
            file_rows += [f"- {image}: image in {share.file}" for image in share.images]
    if file_rows:
        lines += ["## Files", "", *file_rows, ""]

    other_links = []
    for item in items:
        for url in item.links:
            if not find_share_links([url]) and url not in [u for u, _ in other_links]:
                other_links.append((url, item.number))
    if other_links:
        lines += ["## Links", "", *[f"- {url} (message {number})" for url, number in other_links], ""]

    return "\n".join(lines).rstrip() + "\n"


def _counts(items: list[Item], saved: dict[int, SavedMedia], shares: dict[str, ShareResult]) -> dict[str, int]:
    counts = {"images": 0, "videos": 0, "files": 0, "frames": 0, "chatgpt": 0}
    for item in items:
        if not item.media or item.media.kind not in DOWNLOADABLE:
            continue
        entry = saved.get(item.number)
        if item.media.kind in IMAGE_KINDS:
            counts["images"] += 1
        elif item.media.kind in VIDEO_KINDS:
            counts["videos"] += 1
        else:
            counts["files"] += 1
        if entry:
            counts["frames"] += len(entry.frames)
    counts["chatgpt"] = len(shares)
    return counts


async def write_bundle(
    selection: Selection,
    root: Path,
    max_file_bytes: int,
    fetch_chatgpt: bool = True,
    share_fetcher: ShareFetcher = fetch_shares,
    now: datetime | None = None,
) -> BundleResult:
    now = (now or datetime.now()).astimezone()
    number_items(selection.items)
    out_dir = make_bundle_dir(root, selection.slug, now)

    saved: dict[int, SavedMedia] = {}
    to_download = [item for item in selection.items if item.media and item.media.kind in DOWNLOADABLE]
    for index, item in enumerate(to_download, 1):
        _log(f"Downloading {index}/{len(to_download)}: {LABELS.get(item.media.kind)} from message {item.number}")
        saved[item.number] = await save_media(item, out_dir, index, max_file_bytes)

    share_urls: list[str] = []
    for item in selection.items:
        for url in item_share_links(item):
            if url not in share_urls:
                share_urls.append(url)
    shares: dict[str, ShareResult] = {}
    if share_urls:
        if fetch_chatgpt:
            for result in await share_fetcher(share_urls, out_dir):
                shares[result.url] = result
        else:
            shares = {url: ShareResult(url=url, error="skipped (--no-chatgpt)") for url in share_urls}

    request = out_dir / "request.md"
    request.write_text(render(selection, saved, shares, now), encoding="utf-8")
    point_latest(root, out_dir)

    counts = _counts(selection.items, saved, shares)
    problems = [f"message {number}: {entry.skipped}" for number, entry in saved.items() if entry.skipped]
    problems += [f"ChatGPT {r.url}: {r.error}" for r in shares.values() if r.error]
    return BundleResult(
        request=request,
        messages=len(selection.items),
        images=counts["images"],
        videos=counts["videos"],
        files=counts["files"],
        chatgpt=sum(1 for r in shares.values() if r.file),
        problems=problems,
    )
