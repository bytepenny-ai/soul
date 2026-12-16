"""Official public feeds for the world overview (central banks, regulators). Only headlines and links, never article
text. Checked 2026-12-03."""

OFFICIAL_FEEDS: tuple[tuple[str, str], ...] = (
    ("SEC", "https://www.sec.gov/news/pressreleases.rss"),
    ("Federal Reserve", "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("ECB", "https://www.ecb.europa.eu/rss/press.html"),
    ("Bank of England", "https://www.bankofengland.co.uk/rss/news"),
    ("ESMA", "https://www.esma.europa.eu/rss.xml"),
    ("Bank of Japan", "https://www.boj.or.jp/en/rss/whatsnew.xml"),
    ("Bank of Canada", "https://www.bankofcanada.ca/content_type/press-releases/feed/"),
)
