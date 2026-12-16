"""Small data helpers, no connection: text.find (a pattern match), list.find (first item matching a field test),
object.fill (named fields with defaults), date.add (a date some days on), list.format (a list as lines) and
text.parse (JSON or CSV text to data).

Patterns come from the workflow's author; inputs are size-capped and never read as templates."""

import csv
import io
import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.engine.actions import Action, ActionContext, ActionError

MAX_TEXT = 20_000
MAX_PATTERN = 300
MAX_ITEMS = 500
TESTS = ("starts_with", "contains", "equals")
MAX_LINES, MAX_LINE = 200, 400


class TextFindAction(Action):
    key = "text.find"
    title = "Find text with a pattern"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        text, pattern = params.get("text"), params.get("pattern")
        if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_PATTERN:
            raise ActionError(f"text.find needs pattern: a pattern of up to {MAX_PATTERN} characters")
        try:
            found = re.search(pattern, str(text or "")[:MAX_TEXT], re.MULTILINE)
        except re.error as error:
            raise ActionError(f"text.find: the pattern isn't valid ({error})") from error
        group = int(params.get("group") or 0)
        try:
            value = found.group(group) if found else ""
        except IndexError as error:
            raise ActionError(f"text.find: the pattern has no group {group}") from error
        return {"found": bool(found), "value": value or ""}


class ListFindAction(Action):
    key = "list.find"
    title = "Find the first matching item of a list"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        items, field, test = params.get("items"), params.get("field"), params.get("test", "equals")
        if not isinstance(items, list) or not isinstance(field, str) or test not in TESTS:
            raise ActionError(f"list.find needs items (a list), field, and test: one of {', '.join(TESTS)}")
        wanted = str(params.get("to", "")).lower()
        skip = params.get("skip_if_true") or []
        for item in items[:MAX_ITEMS]:
            if not isinstance(item, dict) or any(item.get(name) is True for name in skip):
                continue
            value = str(item.get(field) or "")
            if self._matches(test, value.lower(), wanted):
                return {"found": True, "item": item, "value": value}
        return {"found": False, "item": None, "value": ""}

    @staticmethod
    def _matches(test: str, value: str, wanted: str) -> bool:
        if test == "starts_with":
            return value.startswith(wanted)
        return wanted in value if test == "contains" else value == wanted


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


class ListFormatAction(Action):
    key = "list.format"
    title = "Write a list as lines of text"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        items, line = params.get("items"), params.get("line")
        if not isinstance(items, list) or not isinstance(line, str) or not line:
            raise ActionError('list.format needs items (a list) and line, like "{title}: {amount}"')
        lines = []
        for item in items[:MAX_LINES]:
            fields = _Blank(
                {k: ("" if v is None else v) for k, v in item.items()} if isinstance(item, dict) else {"item": item}
            )
            try:
                lines.append(line.format_map(fields)[:MAX_LINE])
            except (ValueError, IndexError, AttributeError) as error:
                raise ActionError(f"list.format: the line isn't valid ({error})") from error
        return {"count": len(items), "text": str(params.get("separator", "\n")).join(lines)}


class DateAddAction(Action):
    key = "date.add"
    title = "A date some days from today"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        try:
            days = int(str(params.get("days") or 0).strip())
            start = date.fromisoformat(str(params["from"])) if params.get("from") else datetime.now(UTC).date()
        except (ValueError, TypeError) as error:
            raise ActionError(
                "date.add needs days (a whole number) and, optionally, from (a date like 2026-12-31)"
            ) from error
        if abs(days) > 36500:
            raise ActionError("date.add: days must be within 100 years")
        return {"date": (start + timedelta(days=days)).isoformat()}


class ObjectFillAction(Action):
    key = "object.fill"
    title = "Fill in the missing fields of an object"

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        given, defaults = params.get("value"), params.get("defaults")
        if not isinstance(defaults, dict) or not defaults:
            raise ActionError("object.fill needs defaults: an object of the fields to keep and their default values")
        found = given if isinstance(given, dict) else {}
        return {"value": {k: (found[k] if found.get(k) not in (None, "") else v) for k, v in defaults.items()}}


class TextParseAction(Action):
    key = "text.parse"
    title = "Read a JSON or CSV text"
    JSON_START = re.compile(r"[\[{]")

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text") or "")[: MAX_TEXT * 10]
        value = self._csv(text) if params.get("format") == "csv" else self._json(text)
        fields = params.get("fields")
        if isinstance(fields, dict) and fields:  # kept fields; empty ones get defaults
            items = value if isinstance(value, list) else [value]
            value = [
                {k: (item.get(k) if item.get(k) not in (None, "") else d) for k, d in fields.items()}
                for item in items[:MAX_ITEMS]
                if isinstance(item, dict)
            ]
        return {"value": value, "count": len(value) if isinstance(value, list) else 0}

    def _json(self, text: str) -> Any:
        """The first JSON list or object in the text (AI answers often wrap it in words or a code block)."""
        decoder = json.JSONDecoder()
        for found in self.JSON_START.finditer(text):
            try:
                return decoder.raw_decode(text, found.start())[0]
            except json.JSONDecodeError:
                continue
        raise ActionError("text.parse: no JSON list or object in the text")

    @staticmethod
    def _csv(text: str) -> list[dict[str, str]]:
        """Rows as objects named by the first line (also semicolon and tab). Names made plain."""
        sample = text[:2000]
        delimiter = max((",", ";", "\t"), key=sample.count)
        rows = list(csv.reader(io.StringIO(text.strip()), delimiter=delimiter))
        if len(rows) < 2:
            raise ActionError("text.parse: a CSV needs a line of column names and at least one row")
        names = [re.sub(r"[^a-z0-9]+", "_", n.strip().lower()).strip("_") for n in rows[0]]
        return [
            {n: c.strip() for n, c in zip(names, row, strict=False) if n}
            for row in rows[1 : MAX_ITEMS + 1]
            if any(c.strip() for c in row)
        ]
