"""RSS and Atom feeds as entry lists."""

import pytest

from app.connectors.feeds import FeedReader

RSS = """<?xml version="1.0"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>x</title>
<item><title>First &amp; best</title><link>https://a.test/1</link><guid>g1</guid><dc:creator>dana</dc:creator>
<description>&lt;p&gt;Hello &lt;b&gt;world&lt;/b&gt;&lt;/p&gt;</description>
<pubDate>Thu, 20 Nov 2026 08:00:00 GMT</pubDate>
<comments>https://a.test/1#c</comments></item><item><title>Second</title><link>https://a.test/2</link></item></channel></rss>"""
ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>tag:1</id><title>Atom one</title>
<link rel="alternate" href="https://b.test/1"/><summary>Short</summary><author><name>lior</name></author>
<updated>2026-11-20T08:00:00Z</updated></entry></feed>"""


def test_rss_and_atom_entries():
    first, second = FeedReader.entries(RSS)
    assert first == {
        "id": "g1",
        "title": "First & best",
        "link": "https://a.test/1",
        "text": "Hello world",
        "author": "dana",
        "published": "Thu, 20 Nov 2026 08:00:00 GMT",
        "comments": "https://a.test/1#c",
    }
    assert second["id"] == "https://a.test/2" and second["text"] == ""
    (entry,) = FeedReader.entries(ATOM)
    assert entry["link"] == "https://b.test/1" and entry["author"] == "lior" and entry["text"] == "Short"


def test_not_a_feed():
    with pytest.raises(ValueError, match="Not an RSS or Atom feed"):
        FeedReader.entries("<html><body>oops")
