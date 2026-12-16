"""An email's HTML part: direction (dir="rtl" when needed), the wrapper, a cleaner for organization HTML (safe tags
only) and escaped {words}."""

import html
import re
from html.parser import HTMLParser
from typing import Any

from app.usecases.mail_markdown import MailMarkdown

RTL_LANGUAGES = {"he", "ar", "fa", "ur", "yi"}
RTL_LETTERS = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")
LTR_LETTERS = re.compile(r"[A-Za-z\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff]")
WORDS = re.compile(r"\{([a-z_]+)\}")
MAX_VALUE = 2000

TAGS = {
    "p", "br", "div", "span", "b", "strong", "i", "em", "u", "a", "ul", "ol", "li", "img", "hr", "blockquote",
    "h1", "h2", "h3", "h4", "table", "thead", "tbody", "tr", "td", "th", "small", "center",
}  # fmt: skip
VOID = {"br", "img", "hr"}
SKIP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "form", "textarea", "select", "head", "title"}
CELL = {"colspan", "rowspan", "align", "valign"}
ATTRS = {
    "a": {"href"},
    "img": {"src", "alt", "width", "height"},
    "td": CELL,
    "th": CELL,
    "table": {"width", "align", "cellpadding", "cellspacing", "border"},
}
EVERYWHERE = {"style", "dir", "align", "lang"}
STYLES = {
    "color", "background", "background-color", "font-size", "font-weight", "font-style", "font-family", "text-align",
    "text-decoration", "line-height", "padding", "margin", "border", "border-top", "border-bottom", "border-radius",
    "width", "max-width", "height", "direction", "display",
}  # fmt: skip
SAFE_VALUE = re.compile(r"^[\w\s#%.,()\-'\"/]*$")  # no ; : { } < >
UNSAFE_VALUE = re.compile(r"url\s*\(|expression|import|javascript|behavior", re.I)


class _Cleaner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIP_WITH_CONTENT:
            self.skipping += 1
        elif tag in TAGS and not self.skipping:
            self.out.append(f"<{tag}{self._attributes(tag, attrs)}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in TAGS and not self.skipping:
            self.out.append(f"<{tag}{self._attributes(tag, attrs)}>")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIP_WITH_CONTENT:
            self.skipping = max(0, self.skipping - 1)
        elif tag in TAGS and tag not in VOID and not self.skipping:
            self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.out.append(html.escape(data, quote=False))

    @classmethod
    def _attributes(cls, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        kept = []
        for name, value in attrs:
            text = (value or "").strip()
            if name in ATTRS.get(tag, set()) | EVERYWHERE:
                if name == "style":
                    text = cls._style(text)
                elif name == "href" and not re.match(r"(https?://|mailto:)", text, re.I):
                    continue
                elif name == "src" and not re.match(r"https://", text, re.I):
                    continue
                if text:
                    kept.append(f' {name}="{html.escape(text, quote=True)}"')
        if tag == "a":
            kept.append(' target="_blank" rel="noopener"')
        return "".join(kept)

    @staticmethod
    def _style(text: str) -> str:
        parts = []
        for rule in text.split(";"):
            name, _, value = rule.partition(":")
            if name.strip().lower() in STYLES and SAFE_VALUE.match(value) and not UNSAFE_VALUE.search(value):
                parts.append(f"{name.strip().lower()}:{value.strip()}")
        return ";".join(parts)


class MailHtml:
    @staticmethod
    def direction(language: str, *texts: str, explicit: str = "") -> str:
        """ "rtl" or "ltr": the person's choice, else the text's script, else the email's language."""
        if explicit in ("rtl", "ltr"):
            return explicit
        for text in texts:
            right, left = len(RTL_LETTERS.findall(text)), len(LTR_LETTERS.findall(text))
            if right + left:
                return "rtl" if right >= left else "ltr"
        return "rtl" if language.split("-")[0] in RTL_LANGUAGES else "ltr"

    @staticmethod
    def wrap(inner: str, direction: str) -> str:
        align = "right" if direction == "rtl" else "left"
        style = (
            f"font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.55;color:#1f2933;text-align:{align}"
        )
        return f'<div dir="{direction}" style="{style}">{inner}</div>'

    @staticmethod
    def clean(source: str) -> str:
        """Organization HTML, kept to safe tags, attributes and styles."""
        cleaner = _Cleaner()
        cleaner.feed(source)
        cleaner.close()
        return "".join(cleaner.out)

    @classmethod
    def fill(cls, template: str, values: dict[str, Any], rich: str = "") -> str:
        """{word} replaced in HTML: values escaped; the `rich` one is Markdown shown as HTML."""

        def put(found: re.Match[str]) -> str:
            name = found.group(1)
            if name not in values:
                return found.group(0)
            text = str(values[name])[: MAX_VALUE * 10 if name == rich else MAX_VALUE]
            return MailMarkdown.render(text) if name == rich else html.escape(text, quote=True)

        return cls.clean(WORDS.sub(put, template))
