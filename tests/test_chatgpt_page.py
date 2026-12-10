import asyncio

import pytest

from tgpull import chatgpt

CHAT = """<html><head><title>ChatGPT - Chart colors</title></head><body><main>
<div data-message-role="user"><div data-user-message-bubble>make it purple</div><button>Copy</button></div>
<div data-message-role="assistant"><div data-assistant-markdown-root><p>Use this:</p>
<pre><code data-code-language="css">.reg { color: #8b5cf6 }
</code></pre></div><button>Copy</button></div>
</main></body></html>"""

UNKNOWN_LAYOUT = "<html><body><main><article>" + "The totals row must sum only paid orders. " * 10 + "</article></main></body></html>"
EMPTY = "<html><body><main>Sign in</main></body></html>"


def read(tmp_path, html: str) -> tuple[chatgpt.ShareResult, str]:
    page = tmp_path / "share.html"
    page.write_text(html, encoding="utf-8")

    async def run():
        from playwright.async_api import async_playwright
        async with async_playwright() as playwright:
            try:
                browser = await chatgpt._launch(playwright)
            except Exception as exc:
                pytest.skip(f"no Chrome to test with ({type(exc).__name__})")
            context = await browser.new_context()
            result = await chatgpt._fetch_one(context, page.as_uri(), tmp_path, "chatgpt-1")
            await browser.close()
            return result

    result = asyncio.run(run())
    saved = (tmp_path / result.file).read_text(encoding="utf-8") if result.file else ""
    return result, saved


def test_reads_roles_and_keeps_code_fenced(tmp_path):
    result, saved = read(tmp_path, CHAT)
    assert (result.title, result.messages, result.error) == ("Chart colors", 2, None)
    assert "## User\n\nmake it purple\n" in saved
    assert "## ChatGPT\n\nUse this:\n\n```css\n.reg { color: #8b5cf6 }\n```" in saved
    assert "Copy" not in saved


def test_unknown_layout_still_saves_the_page_text(tmp_path, monkeypatch):
    monkeypatch.setattr(chatgpt, "WAIT_MS", 300)
    result, saved = read(tmp_path, UNKNOWN_LAYOUT)
    assert result.error is None and result.messages == 1
    assert "## Page text (the chat layout was not recognised)" in saved
    assert "The totals row must sum only paid orders." in saved


def test_empty_page_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(chatgpt, "WAIT_MS", 300)
    result, _ = read(tmp_path, EMPTY)
    assert result.file is None and "no messages on the page" in result.error
