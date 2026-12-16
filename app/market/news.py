"""Headlines for one asset: shared feeds matched by its names and market, plus SEC filings for US stocks. Titles and
links only."""

import re
from typing import Any

CENTRAL_BANK = {  # currency -> source name in feed lines
    "USD": "Federal Reserve", "GBP": "Bank of England", "JPY": "Bank of Japan", "CAD": "Bank of Canada",
}  # fmt: skip
CONTEXT = {  # kind -> market-wide sources
    "stock": ("Federal Reserve", "SEC"), "index": ("Federal Reserve", "SEC"), "crypto": ("SEC",),
    "currency": ("ECB",),
}  # fmt: skip
ALIASES = {"ILS": ("shekel", "Bank of Israel"), "BTC": ("bitcoin",), "ETH": ("ethereum",)}
MAX_LINES = 8
SEC_FILINGS = (
    "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={ticker}&owner=include&count=10&output=atom"
)
TICKER = re.compile(r"[A-Z]{1,5}")


class AssetNews:
    @classmethod
    def words(cls, row: dict[str, Any]) -> list[str]:
        found = [
            str(row.get("symbol") or ""),
            str(row.get("name") or "").split(" against ")[0],
            str(row.get("id") or ""),
        ]
        found += list(ALIASES.get(str(row.get("symbol") or "").upper(), ()))
        return [w for w in dict.fromkeys(found) if len(w) >= 3]

    @classmethod
    def pick(cls, row: dict[str, Any], lines: list[str]) -> list[str]:
        """Feed lines about this asset first, then market-wide ones."""
        words = [w.lower() for w in cls.words(row)]
        sources = {*CONTEXT.get(str(row.get("kind")), ()), CENTRAL_BANK.get(str(row.get("symbol")).upper(), "")}
        own = [x for x in lines if any(w in x.lower() for w in words)]
        wide = [x for x in lines if x not in own and any(f"({s})" in x for s in sources if s)]
        return (own + wide)[:MAX_LINES]

    @staticmethod
    def filings_url(row: dict[str, Any]) -> str:
        ticker = str(row.get("symbol") or row.get("id") or "").upper()
        return SEC_FILINGS.format(ticker=ticker) if row.get("kind") == "stock" and TICKER.fullmatch(ticker) else ""

    @staticmethod
    def filing_lines(entries: Any) -> list[str]:
        return [
            f"• {str(e.get('published', ''))[:10]} {str(e.get('title', '')).strip()[:120]} (SEC filings)"
            for e in (entries if isinstance(entries, list) else [])[:4]
            if isinstance(e, dict) and e.get("title")
        ]
