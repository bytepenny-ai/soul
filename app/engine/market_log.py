"""The market forecast log: one record per item per day, checked against what happened once later prices exist. The
checked records give the card's live score. News tone is saved for later testing."""

import re
from typing import Any

from app.market.stats import Stats
from app.market.watchlist import NAMESPACE
from app.services.kv_service import KvService

KEEP = 400  # per item; older removed


class ForecastLog:
    def __init__(self, kv: KvService) -> None:
        self.kv = kv

    @staticmethod
    def prefix(ticker: str) -> str:
        return "log/" + re.sub(r"[^A-Za-z0-9._\-]", "_", ticker) + "/"

    async def record(self, tenant: str, ticker: str, day: str, entry: dict[str, Any]) -> None:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            await self.kv.put(tenant, NAMESPACE, self.prefix(ticker) + day, {**entry, "day": day})

    async def check(self, tenant: str, ticker: str, dated: list[tuple[str, float]]) -> dict[str, Any]:
        """Checks records past their horizon; gives the live score of all checked records."""
        found = sorted(await self.kv.list(tenant, NAMESPACE, self.prefix(ticker), KEEP + 50), key=lambda kv: kv[0])
        where = {day: i for i, (day, _) in enumerate(dated)}
        checked = []
        for key, entry in found:
            if not isinstance(entry, dict):
                continue
            if "up" not in entry:
                i, days = where.get(str(entry.get("day"))), int(entry.get("horizon") or 5)
                if i is None or i + days >= len(dated):
                    continue
                later = dated[i + days][1]
                entry = {**entry, "up": int(later > float(entry["last"])), "inside": int(
                    float(entry["low"]) <= later <= float(entry["high"]))}  # fmt: skip
                await self.kv.put(tenant, NAMESPACE, key, entry)
            checked.append(entry)
        for key, _ in found[: max(0, len(found) - KEEP)]:
            await self.kv.delete(tenant, NAMESPACE, key)
        if not checked:
            return {"live_count": 0}
        odds, ups = [float(e["p_up"]) for e in checked], [int(e["up"]) for e in checked]
        return {
            "live_count": len(checked),
            "live_brier": round(Stats.brier(odds, ups), 4),
            "live_inside": round(sum(int(e["inside"]) for e in checked) / len(checked), 3),
        }
