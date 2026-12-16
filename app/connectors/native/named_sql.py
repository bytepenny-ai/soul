"""Turns :name SQL placeholders into each driver's style and the values into a list. Values are always bound, never
pasted in, so they can't change the statement. Quoted text, comments and PostgreSQL "::" casts are left alone."""

import json
import re
from typing import Any, Literal

from app.engine.actions import ActionError

TOKEN = re.compile(
    r"""'(?:[^'\\]|\\.|'')*'|"(?:[^"\\]|\\.|"")*"|`[^`]*`|--[^\n]*|/\*.*?\*/|::|%|:([A-Za-z_][A-Za-z0-9_]*)""", re.S
)
SIMPLE = (str, int, float, bool, type(None))


class NamedSql:
    def __init__(self, style: Literal["format", "dollar"]) -> None:
        self.style = style  # format: %s (MySQL); dollar: $1, $2 (PostgreSQL)

    def convert(self, sql: str, values: dict[str, Any]) -> tuple[str, list[Any]]:
        order: list[Any] = []
        positions: dict[str, int] = {}

        def swap(found: re.Match[str]) -> str:
            name = found.group(1)
            if name is None:  # (MySQL's driver reads every % as a marker with values, so double them)
                return found.group(0).replace("%", "%%") if self.style == "format" else found.group(0)
            if name not in values:
                raise ActionError(f"The SQL uses :{name} but params has no {name!r}")
            if self.style == "dollar":  # a repeated name reuses its number
                if name not in positions:
                    order.append(self._bound(name, values[name]))
                    positions[name] = len(order)
                return f"${positions[name]}"
            order.append(self._bound(name, values[name]))
            return "%s"

        marked = TOKEN.sub(swap, sql)
        return (marked, order) if order else (sql, [])

    @staticmethod
    def _bound(name: str, value: Any) -> Any:
        if isinstance(value, SIMPLE):
            return value
        try:
            return json.dumps(value)  # lists and objects go in as JSON
        except (TypeError, ValueError) as error:
            raise ActionError(f"The value of {name!r} can't be sent to the database") from error
