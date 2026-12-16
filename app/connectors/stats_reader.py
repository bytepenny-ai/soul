"""Statistics cubes (ECB SDMX-JSON, Eurostat JSON-stat) as flat rows (read_as: sdmx, jsonstat): value, `date` and
other dimensions by name, like {"date": "2026-12-02", "value": 1.0907, "CURRENCY": "USD"}."""

from itertools import product
from typing import Any


class StatsReader:
    @classmethod
    def sdmx(cls, body: Any) -> list[dict[str, Any]]:
        try:
            series = body["dataSets"][0].get("series") or {}
            dimensions = body["structure"]["dimensions"]
            times = [v["id"] for v in dimensions["observation"][0]["values"]]
            axes = dimensions.get("series", [])
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError("The answer isn't an SDMX-JSON data set") from error
        rows: list[dict[str, Any]] = []
        for key, one in series.items():
            named = {axis["id"]: axis["values"][int(i)]["id"] for axis, i in zip(axes, key.split(":"), strict=False)}
            for index, observation in (one.get("observations") or {}).items():
                value = observation[0] if observation else None
                if value is not None:
                    rows.append({"date": times[int(index)], "value": float(value), **named})
        return sorted(rows, key=lambda r: r["date"])

    @classmethod
    def jsonstat(cls, body: Any) -> list[dict[str, Any]]:
        try:
            ids, values = body["id"], body["value"]
            categories = {
                d: sorted(body["dimension"][d]["category"]["index"].items(), key=lambda kv: kv[1]) for d in ids
            }
        except (KeyError, TypeError) as error:
            raise ValueError("The answer isn't a JSON-stat data set") from error
        if isinstance(values, list):
            values = {str(i): v for i, v in enumerate(values) if v is not None}
        rows: list[dict[str, Any]] = []
        for flat, picked in enumerate(product(*[[name for name, _ in categories[d]] for d in ids])):
            if str(flat) in values and values[str(flat)] is not None:
                row = dict(zip(ids, picked, strict=True))
                time = next((d for d in ("time", "TIME_PERIOD") if d in row), None)
                if time:
                    row["date"] = row.pop(time)
                rows.append({**row, "value": float(values[str(flat)])})
        return sorted(rows, key=lambda r: str(r.get("date", "")))
