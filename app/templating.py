"""Values like "{{ steps.fetch.output.body.id }}" in workflows and manifests.

Lookups only, no code. A string that is one expression keeps the value's type; inside text it becomes text.

Encodings wrap a value in a one-key dict: $base64url, $base64, $json, $lower and $flatten (a list of lists as one
list).
"""

import base64
import json
import re
from typing import Any

EXPRESSION = re.compile(r"\{\{\s*([A-Za-z_][\w.\-]*)\s*\}\}")
SKIPPED = "$skipped"  # marks a skipped step: reads through it are empty, not errors


class TemplateError(Exception):
    pass


def _text(value: Any) -> bytes:
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).encode()


def _flatten(value: Any) -> list:
    """Each entry's items in one list (lists, or results holding "value" or "body" lists)."""
    if not isinstance(value, list):
        raise TemplateError("$flatten needs a list")
    items: list = []
    for entry in value:
        inner = entry.get("value", entry.get("body")) if isinstance(entry, dict) else entry
        if isinstance(inner, list):
            items.extend(inner)
        elif entry is not None:
            items.append(entry)
    return items


FUNCTIONS = {
    "$base64url": lambda value: base64.urlsafe_b64encode(_text(value)).decode().rstrip("="),
    "$base64": lambda value: base64.b64encode(_text(value)).decode(),
    "$json": lambda value: json.dumps(value, ensure_ascii=False),
    "$flatten": _flatten,
    "$lower": lambda value: value.lower() if isinstance(value, str) else value,
}


class Template:
    @classmethod
    def render(cls, value: Any, scope: dict[str, Any]) -> Any:
        if isinstance(value, str):
            return cls._render_text(value, scope)
        if isinstance(value, dict):
            if len(value) == 1 and next(iter(value)) in FUNCTIONS:
                name, inner = next(iter(value.items()))
                return FUNCTIONS[name](cls.render(inner, scope))
            return {key: cls.render(item, scope) for key, item in value.items()}
        if isinstance(value, list):
            return [cls.render(item, scope) for item in value]
        return value

    @classmethod
    def lookup(cls, path: str, scope: dict[str, Any]) -> Any:
        value: Any = scope
        for part in path.split("."):
            if isinstance(value, dict) and value.get(SKIPPED) is True:
                return None  # skipped step: its outputs read as empty
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                value = value[int(part)]
            else:
                raise TemplateError(f"Nothing at {path!r} (stopped at {part!r})")
        return value

    @classmethod
    def _render_text(cls, text: str, scope: dict[str, Any]) -> Any:
        whole = EXPRESSION.fullmatch(text.strip())
        if whole:
            return cls.lookup(whole.group(1), scope)
        return EXPRESSION.sub(lambda m: cls._as_text(cls.lookup(m.group(1), scope)), text)

    @staticmethod
    def _as_text(value: Any) -> str:
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return "" if value is None else str(value)
