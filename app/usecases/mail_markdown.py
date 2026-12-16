"""A small, safe Markdown for the emails people write: paragraphs, **bold**, *italic*, [links](https://...), bare
links, "- " bullet lists and "1. " numbered lists. Everything is HTML-escaped first, so nothing a person types (or a
customer's name) can add a tag. `plain` gives the same text without the marks, for the plain-text part of the email.
A backslash keeps a mark as it is (\\* is a star): `literal` adds them for values that are not meant as Markdown."""

import html
import re

MARKS = "\\*_[]()#>`-"
ESCAPED = re.compile(r"\\([\\*_\[\]()#>`\-])")
BULLET = re.compile(r"^\s{0,3}[-*•]\s+(.*)$")
NUMBER = re.compile(r"^\s{0,3}\d{1,3}[.)]\s+(.*)$")
INLINE = re.compile(
    r"\[(?P<label>[^\]\n]{1,300})\]\((?P<href>(?:https?://|mailto:)[^\s)]{1,2000})\)"
    r"|(?P<bare>https?://[^\s<>\"]{1,2000})"
    r"|\*\*(?P<bold>[^*\n]{1,2000}?)\*\*"
    r"|(?<![\w*])\*(?P<italic>[^*\s](?:[^*\n]{0,1998}[^*\s])?)\*(?![\w*])"
)
TRAILING = ".,;:!?)\u05be"  # not part of a link ending a sentence


class MailMarkdown:
    @staticmethod
    def literal(value: object) -> str:
        """A value that must stay as typed: its marks are escaped."""
        return "".join("\\" + c if c in MARKS else c for c in str(value))

    @classmethod
    def render(cls, source: str) -> str:
        """The HTML of the blocks (no wrapper)."""
        blocks = re.split(r"\n\s*\n", source.replace("\r\n", "\n").replace("\r", "\n").strip())
        return "".join(cls._block(b) for b in blocks if b.strip())

    @classmethod
    def plain(cls, source: str) -> str:
        """The text without marks: links read "label (address)"."""
        return ESCAPED.sub(r"\1", INLINE.sub(cls._unmark, source))

    @classmethod
    def _block(cls, block: str) -> str:
        lines = [x for x in block.split("\n") if x.strip()]
        for pattern, tag in ((BULLET, "ul"), (NUMBER, "ol")):
            if all(pattern.match(x) for x in lines):
                items = "".join(f"<li>{cls._inline(pattern.match(x).group(1))}</li>" for x in lines)
                return f'<{tag} style="margin:0 0 12px;padding:0 24px">{items}</{tag}>'
        text = "<br>".join(cls._inline(x.strip()) for x in lines)
        return f'<p style="margin:0 0 12px">{text}</p>'

    @classmethod
    def _inline(cls, text: str) -> str:
        kept: list[str] = []

        def hide(match: re.Match[str]) -> str:  # an escaped mark waits aside
            kept.append(match.group(1))
            return f"\x00{len(kept) - 1}\x00"

        safe = html.escape(ESCAPED.sub(hide, text), quote=True)
        done = INLINE.sub(cls._mark, safe)
        return re.sub(r"\x00(\d+)\x00", lambda m: html.escape(kept[int(m.group(1))]), done)

    @classmethod
    def _mark(cls, found: re.Match[str]) -> str:
        if found.group("href"):
            return cls._link(found.group("href"), found.group("label"))
        if found.group("bare"):
            address = found.group("bare")
            cut = len(address) - len(address.rstrip(TRAILING))
            tail = address[len(address) - cut :] if cut else ""
            return cls._link(address[: len(address) - cut], address[: len(address) - cut]) + tail
        if found.group("bold") is not None:
            return f"<strong>{INLINE.sub(cls._mark, found.group('bold'))}</strong>"
        return f"<em>{found.group('italic')}</em>"

    @staticmethod
    def _link(href: str, label: str) -> str:
        return f'<a href="{href}" style="color:#1a56db" target="_blank" rel="noopener">{label}</a>'

    @staticmethod
    def _unmark(found: re.Match[str]) -> str:
        if found.group("href"):
            label, href = found.group("label"), found.group("href")
            return label if label == href else f"{label} ({href})"
        if found.group("bare"):
            return found.group("bare")
        return found.group("bold") if found.group("bold") is not None else found.group("italic")
