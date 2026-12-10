from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable

Downloader = Callable[[Path], Awaitable[object]]

IMAGE_KINDS = {"photo", "image"}
VIDEO_KINDS = {"video", "video_note"}


@dataclass
class Media:
    kind: str
    ext: str = ""
    name: str | None = None
    size: int | None = None
    duration: float | None = None
    note: str | None = None
    download: Downloader | None = None


@dataclass
class Reply:
    id: int
    sender: str | None = None
    snippet: str | None = None
    quote: str | None = None


@dataclass
class Preview:
    url: str
    title: str | None = None
    description: str | None = None


@dataclass
class Item:
    id: int
    date: datetime
    sender: str
    text: str = ""
    is_you: bool = False
    note: bool = False
    forwarded_from: str | None = None
    grouped_id: int | None = None
    media: Media | None = None
    reply: Reply | None = None
    links: list[str] = field(default_factory=list)
    preview: Preview | None = None


@dataclass
class Selection:
    title: str
    source: str
    slug: str
    items: list[Item]
