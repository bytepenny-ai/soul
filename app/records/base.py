"""The CRM's records (create, get, update, find, delete), the same shape in every store: {id, created_at, updated_at,
...fields}. find's `where`: {field: value} is equal; {field: {"lte": ...}} compares (eq, ne, lt, lte, gt, gte, in,
not_in, contains, empty)."""

from abc import ABC, abstractmethod
from typing import Any


class RecordStore(ABC):
    needs_target = False  # outside stores need a location (base or project)

    @abstractmethod
    async def create(self, table: str, fields: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    async def get(self, table: str, record_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def update(self, table: str, record_id: str, fields: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    async def find(self, table: str, where: dict[str, Any], sort: str, limit: int) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def delete(self, table: str, record_id: str) -> bool: ...

    @staticmethod
    def _number(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _test(cls, have: Any, op: str, want: Any) -> bool:
        if op in ("in", "not_in"):
            wanted = [str(w).casefold() for w in (want if isinstance(want, list) else [want])]
            return (str(have).casefold() in wanted) == (op == "in")
        if op == "contains":
            return (
                str(want).lower() in (" ".join(map(str, have)) if isinstance(have, list) else str(have or "")).lower()
            )
        if op == "empty":
            return (have in (None, "", [])) == bool(want)
        if op in ("eq", "ne"):
            same = str(have if have is not None else "").casefold() == str(want if want is not None else "").casefold()
            return same if op == "eq" else not same
        a, b = cls._number(have), cls._number(want)
        left, right = (a, b) if a is not None and b is not None else (str(have or ""), str(want))
        return {"lt": left < right, "lte": left <= right, "gt": left > right, "gte": left >= right}[op]

    @classmethod
    def matches(cls, record: dict[str, Any], where: dict[str, Any]) -> bool:
        for field, test in where.items():
            tests = test if isinstance(test, dict) else {"eq": test}
            if not all(cls._test(record.get(field), op, want) for op, want in tests.items()):
                return False
        return True

    @staticmethod
    def ordered(records: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
        """sort: a field; leading - for newest or largest first."""
        if not sort:
            return records
        field, backwards = sort.lstrip("-"), sort.startswith("-")
        given = [r for r in records if r.get(field) not in (None, "")]
        blank = [r for r in records if r.get(field) in (None, "")]  # records without it come last
        return sorted(given, key=lambda r: str(r[field]), reverse=backwards) + blank
