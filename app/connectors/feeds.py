"""RSS and Atom feeds as a list of entries (read_as: feed): {id, title, link, text, author, published}; text is the
summary without HTML."""

import html
import re
import xml.etree.ElementTree as ET  # no external entities or DTDs (3.13 expat)

TAG = re.compile(r"<[^>]+>")
ATOM = "{http://www.w3.org/2005/Atom}"
DC = "{http://purl.org/dc/elements/1.1/}"
MAX_ENTRIES = 200


class FeedReader:
    @staticmethod
    def entries(text: str) -> list[dict]:
        """ValueError when it isn't a feed."""
        try:
            root = ET.fromstring(text.encode() if isinstance(text, str) else text)
        except ET.ParseError as error:
            raise ValueError(f"Not an RSS or Atom feed: {error}") from error
        items = root.findall("./channel/item") or root.findall(f"{ATOM}entry") or root.findall(".//item")
        return [FeedReader._entry(item) for item in items[:MAX_ENTRIES]]

    @staticmethod
    def _entry(item: ET.Element) -> dict:
        def text_of(*names: str) -> str:
            for name in names:
                found = item.find(name)
                if found is not None and (found.text or "").strip():
                    return found.text.strip()
            return ""

        link = text_of("link")
        if not link:  # Atom: <link href rel="alternate"/>
            links = item.findall(f"{ATOM}link")
            preferred = [x for x in links if x.get("rel", "alternate") == "alternate"] or links
            link = preferred[0].get("href", "") if preferred else ""
        summary = text_of("description", f"{ATOM}summary", f"{ATOM}content")
        author = text_of("author", f"{DC}creator") or text_of(f"{ATOM}author/{ATOM}name")
        return {
            "id": text_of("guid", f"{ATOM}id") or link,
            "title": html.unescape(TAG.sub("", text_of("title", f"{ATOM}title"))).strip(),
            "link": link,
            "text": " ".join(html.unescape(TAG.sub(" ", summary)).split()),
            "author": author,
            "published": text_of("pubDate", f"{ATOM}published", f"{ATOM}updated"),
            "comments": text_of("comments"),
        }
