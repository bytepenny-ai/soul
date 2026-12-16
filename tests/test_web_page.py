"""Web pages as readable text (web connector)."""

from app.connectors.web_page import PageReader

PAGE = (
    """<html><head><title> Bytes &amp; More </title><meta name="description" content="Small tools.">
<style>body{color:red}</style><script>alert(1)</script></head><body>
<header><nav><a href="/">Home</a> <a href="/docs">Docs</a></nav></header>
<main><h1>Welcome</h1><p>We build <b>small</b> tools that run   on your own servers.</p>
<ul><li>Private</li><li>Fast</li></ul><h2>Pricing</h2><p>"""
    + "Plans for teams of any size. " * 10
    + """</p></main>
<footer>Copyright</footer></body></html>"""
)


def test_a_page_becomes_its_title_and_main_text():
    page = PageReader.read(PAGE, "https://x.test")
    assert page["title"] == "Bytes & More" and page["description"] == "Small tools."
    text = page["text"]
    assert text.startswith("# Welcome\nWe build small tools that run on your own servers.")
    assert "- Private\n- Fast" in text and "## Pricing" in text
    for left_out in ("alert", "color:red", "Docs", "Copyright"):
        assert left_out not in text
    assert page["truncated"] is False


def test_long_pages_are_cut_and_say_so():
    page = PageReader.read(PAGE.replace("Plans for teams", "Plans for teams " * 30), "https://x.test", max_chars=500)
    assert len(page["text"]) == 500 and page["truncated"] is True


def test_a_page_without_main_uses_its_body():
    page = PageReader.read(
        "<body><div>" + "Plain text here. " * 20 + "</div><footer>x</footer></body>", "https://x.test"
    )
    assert page["text"].startswith("Plain text here.") and page["text"].endswith("here.")


def test_many_article_cards_keep_the_whole_page():
    cards = "".join(f"<article><h3>Card {n}</h3><p>{'Some words. ' * 5}</p></article>" for n in range(4))
    page = PageReader.read(
        f"<body><section><h1>Hero</h1><p>Intro <b>bold</b>text</p></section>{cards}</body>", "https://x.test"
    )
    assert page["text"].startswith("# Hero\nIntro bold text") and "### Card 3" in page["text"]


def test_one_article_is_the_post():
    post = "<article><h1>Post</h1><p>" + "Story text. " * 30 + "</p></article>"
    page = PageReader.read(f"<body><div>Sidebar links and more</div>{post}</body>", "https://x.test")
    assert page["text"].startswith("# Post") and "Sidebar" not in page["text"]
