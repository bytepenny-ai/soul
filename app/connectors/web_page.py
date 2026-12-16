"""A web page as readable text (read_as: page): title, description and main text, no scripts, menus or footers.
Headings get "#", list items "-". Cut at max_chars."""

import re
from html.parser import HTMLParser

SKIPPED = {
    *("script", "style", "noscript", "svg", "template", "iframe"),  # not text
    *("nav", "header", "footer", "aside", "form", "button"),  # menus and the like
}
BLOCKS = {"p", "div", "section", "article", "main", "br", "tr", "table", "ul", "ol", "blockquote", "pre", "figure"}
HEADINGS = {"h1": "# ", "h2": "## ", "h3": "### ", "h4": "#### ", "h5": "##### ", "h6": "###### "}
VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr"}
SPACED = {"span", "strong", "b", "em", "i", "a", "small", "label", "time", "td", "th", "dt", "dd"}  # "in-house Prompts"
DEFAULT_MAX_CHARS = 20000


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.description = ""
        self.parts: list[str] = []  # the whole body's text
        self.main: list[str] = []  # inside <main>
        self.article: list[str] = []  # <article>: a post's text when there's one
        self.articles = 0
        self._skip = 0
        self._main = 0
        self._article = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "meta":
            found = dict(attrs)
            if (found.get("name") or found.get("property") or "").lower() in ("description", "og:description"):
                self.description = self.description or (found.get("content") or "").strip()
            return
        if tag == "title":
            self._in_title = True
        if tag in SKIPPED and tag not in VOID:
            self._skip += 1
        if tag == "main":
            self._main += 1
        if tag == "article":
            self._article += 1
            self.articles += 1
        if tag in HEADINGS:
            self._add("\n\n" + HEADINGS[tag])
        elif tag == "li":
            self._add("\n- ")
        elif tag in BLOCKS:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in SKIPPED and self._skip:
            self._skip -= 1
        if tag == "main" and self._main:
            self._main -= 1
        if tag == "article" and self._article:
            self._article -= 1
        if tag in HEADINGS or tag in BLOCKS:
            self._add("\n")
        elif tag in SPACED:
            self._add(" ")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self._add(data)

    def _add(self, text: str) -> None:
        if self._skip:
            return
        self.parts.append(text)
        if self._main:
            self.main.append(text)
        if self._article:
            self.article.append(text)


class PageReader:
    @staticmethod
    def read(html_text: str, url: str, max_chars: int = DEFAULT_MAX_CHARS) -> dict:
        collector = _Collector()
        collector.feed(html_text or "")
        collector.close()
        text = PageReader._tidy("".join(collector.parts))  # the page without menus and footers
        main = PageReader._tidy("".join(collector.main))
        post = PageReader._tidy("".join(collector.article)) if collector.articles == 1 else ""  # many: they're cards
        for better in (main, post):
            if len(better) >= 200:  # a tiny one is only part of the page
                text = better
                break
        limit = max(500, int(max_chars or DEFAULT_MAX_CHARS))
        return {
            "title": " ".join(collector.title.split()),
            "description": collector.description,
            "text": text[:limit],
            "url": url,
            "truncated": len(text) > limit,
        }

    @staticmethod
    def _tidy(text: str) -> str:
        lines = [" ".join(line.split()) for line in text.splitlines()]
        lines = [line for line in lines if line and line not in ("-", "#")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
