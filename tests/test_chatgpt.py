from tgpull.chatgpt import ShareMessage, find_share_links, render_share


def test_finds_share_links_once_in_order():
    texts = [
        "see https://chatgpt.com/share/68fea49c-be90-8000-b7db-da3420e66d56 please",
        "old one https://chat.openai.com/share/abc-123 and again "
        "https://chatgpt.com/share/68fea49c-be90-8000-b7db-da3420e66d56",
        "https://example.com/share/nope",
    ]
    assert find_share_links(texts) == [
        "https://chatgpt.com/share/68fea49c-be90-8000-b7db-da3420e66d56",
        "https://chat.openai.com/share/abc-123",
    ]


def test_render_share():
    text = render_share("https://chatgpt.com/share/x", "Chart colors", [
        ShareMessage("user", "make it purple"),
        ShareMessage("assistant", "```css\n.reg { color: #8b5cf6 }\n```", images=["chatgpt-1-img1.png"]),
    ])
    assert text.startswith("# ChatGPT chat: Chart colors\n")
    assert "## User\n\nmake it purple" in text
    assert "## ChatGPT\n\n```css" in text
    assert "![chatgpt-1-img1.png](chatgpt-1-img1.png)" in text
