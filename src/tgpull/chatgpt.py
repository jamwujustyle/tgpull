import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

SHARE_RE = re.compile(
    r"https?://(?:www\.)?(?:chatgpt\.com|chat\.openai\.com)/(?:share|s)/[A-Za-z0-9_-]+",
    re.IGNORECASE,
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
)

EXTRACT_JS = r"""() => {
  for (const pre of document.querySelectorAll('[data-message-role] pre')) {
    const code = pre.querySelector('code') || pre;
    const lang = code.getAttribute('data-code-language') || '';
    const body = code.innerText.replace(/\n+$/, '');
    const fenced = document.createElement('pre');
    fenced.textContent = '```' + lang + '\n' + body + '\n```';
    pre.replaceWith(fenced);
  }
  for (const el of document.querySelectorAll(
    '[data-message-role] button, [data-message-role] [data-message-content-controls]'
  )) el.remove();
  return Array.from(document.querySelectorAll('[data-message-role]')).map(el => {
    const root = el.querySelector('[data-assistant-markdown-root]')
      || el.querySelector('[data-user-message-bubble]') || el;
    const images = Array.from(el.querySelectorAll('img'))
      .filter(img => (img.naturalWidth || img.width) >= 100)
      .map(img => img.currentSrc || img.src)
      .filter(src => src && !src.startsWith('data:'));
    return {role: el.getAttribute('data-message-role'), text: root.innerText.trim(), images};
  });
}"""

PAGE_TEXT_JS = "() => (document.querySelector('main') || document.body).innerText.trim()"
WAIT_MS = 30000

ROLE_NAMES = {"user": "User", "assistant": "ChatGPT", "page": "Page text (the chat layout was not recognised)"}


@dataclass
class ShareMessage:
    role: str
    text: str
    images: list[str] = field(default_factory=list)


@dataclass
class ShareResult:
    url: str
    file: str | None = None
    title: str | None = None
    messages: int = 0
    images: list[str] = field(default_factory=list)
    error: str | None = None


def find_share_links(texts: list[str]) -> list[str]:
    found: list[str] = []
    for text in texts:
        for url in SHARE_RE.findall(text or ""):
            if url not in found:
                found.append(url)
    return found


def render_share(url: str, title: str | None, messages: list[ShareMessage]) -> str:
    lines = [f"# ChatGPT chat: {title or 'untitled'}", "", f"Source: {url}", f"Messages: {len(messages)}", ""]
    for msg in messages:
        lines.append(f"## {ROLE_NAMES.get(msg.role, msg.role.title())}")
        lines.append("")
        if msg.text:
            lines.append(msg.text)
            lines.append("")
        for image in msg.images:
            lines.append(f"![{image}]({image})")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _log(text: str) -> None:
    print(text, file=sys.stderr)


async def _launch(playwright):
    executable = os.environ.get("TGPULL_CHROME")
    if executable:
        return await playwright.chromium.launch(executable_path=executable, headless=True)
    try:
        return await playwright.chromium.launch(channel="chrome", headless=True)
    except Exception:
        return await playwright.chromium.launch(headless=True)


async def _save_images(context, sources: list[str], out_dir: Path, stem: str, start: int) -> list[str]:
    saved = []
    for offset, src in enumerate(sources):
        try:
            response = await context.request.get(src, timeout=30000)
            if not response.ok:
                continue
            kind = (response.headers.get("content-type") or "").split(";")[0]
            ext = {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(kind, ".jpg")
            name = f"{stem}-img{start + offset}{ext}"
            (out_dir / name).write_bytes(await response.body())
            saved.append(name)
        except Exception:
            continue
    return saved


async def _fetch_one(context, url: str, out_dir: Path, stem: str) -> ShareResult:
    result = ShareResult(url=url)
    page = await context.new_page()
    try:
        response = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if response is not None and response.status == 404:
            result.error = "link not found (deleted, or no longer shared)"
            return result
        try:
            await page.wait_for_selector("[data-message-role]", timeout=WAIT_MS)
            raw = await page.evaluate(EXTRACT_JS)
        except Exception:
            text = await page.evaluate(PAGE_TEXT_JS)
            if "just a moment" in text[:2000].lower() or "verify you are human" in text[:2000].lower():
                result.error = "ChatGPT showed a bot check"
                return result
            if len(text) < 200:
                result.error = "no messages on the page (the link may be private)"
                return result
            raw = [{"role": "page", "text": text, "images": []}]
        title = (await page.title()).strip()
        title = re.sub(r"^ChatGPT\s*[-–—:]\s*", "", title)
        result.title = None if title in ("", "ChatGPT") else title

        messages = []
        image_count = 0
        for entry in raw:
            images = await _save_images(context, entry.get("images") or [], out_dir, stem, image_count + 1)
            image_count += len(images)
            result.images.extend(images)
            messages.append(ShareMessage(role=entry.get("role") or "unknown", text=entry.get("text") or "", images=images))

        result.messages = len(messages)
        result.file = f"{stem}.md"
        (out_dir / result.file).write_text(render_share(url, result.title, messages), encoding="utf-8")
        return result
    except Exception as exc:
        result.error = f"could not open the page ({type(exc).__name__})"
        return result
    finally:
        await page.close()


async def fetch_shares(urls: list[str], out_dir: Path) -> list[ShareResult]:
    if not urls:
        return []
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return [ShareResult(url=u, error="Playwright is not installed") for u in urls]

    results = []
    try:
        async with async_playwright() as playwright:
            browser = await _launch(playwright)
            context = await browser.new_context(user_agent=USER_AGENT, locale="en-US",
                                                viewport={"width": 1280, "height": 900})
            for index, url in enumerate(urls, 1):
                _log(f"Reading ChatGPT chat {index}/{len(urls)}: {url}")
                results.append(await _fetch_one(context, url, out_dir, f"chatgpt-{index}"))
            await browser.close()
    except Exception as exc:
        done = {r.url for r in results}
        reason = f"could not start Chrome ({type(exc).__name__}: {exc})".splitlines()[0]
        results += [ShareResult(url=u, error=reason) for u in urls if u not in done]
    return results
