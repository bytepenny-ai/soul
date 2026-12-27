"""A route's AI settings (temperature, reply length...) in a request. The caller's own values win; a service gets only
what it takes, under its own names; and a setting a model still refuses is left out, for that value from then on."""

import re

from app.domain.gateway import ModelRoute
from app.gateway.provider_types import PROVIDER_TYPES, ProviderType
from app.gateway.thinking import ThinkingChoice

REPLY_LENGTH = ("max_tokens", "max_completion_tokens")
SETTING_FIELDS = (
    "temperature",
    "top_p",
    "top_k",
    "repeat_penalty",
    "repetition_penalty",
    "presence_penalty",
    "frequency_penalty",
    "seed",
    *REPLY_LENGTH,
)


class RouteSettings:
    @staticmethod
    def type_of(route: ModelRoute, creds: dict) -> ProviderType:
        """The key's service; without a key, any server at an address."""
        fallback = route.provider if route.provider in PROVIDER_TYPES else "custom"
        return PROVIDER_TYPES.get(creds.get("provider", "")) or PROVIDER_TYPES[fallback]

    @classmethod
    def merged(cls, route: ModelRoute, creds: dict, body: dict) -> dict:
        """The body with the route's settings where the caller gave none."""
        kind, added = cls.type_of(route, creds), {}
        for name, value in (route.settings or {}).items():
            if value is None or name not in kind.settings:
                continue
            fields = kind.repeat_fields if name == "repeat_penalty" else (name,)
            if name == "max_tokens":
                fields = (kind.length_field,)
            if not any(f in body for f in (REPLY_LENGTH if name == "max_tokens" else fields)):
                added |= dict.fromkeys(fields, value)
        merged = {**added, **body}
        if isinstance(merged.get("temperature"), (int, float)):
            merged["temperature"] = min(merged["temperature"], kind.max_temperature)
        return merged


class RequestFit:
    """One request made to fit its model: `request` to send; on a refusal `adapts` leaves out or renames what it
    named (settings, or the Thinking form); `worked` once accepted."""

    MOST_REMEMBERED = 5000
    refused: set[tuple] = set()  # (address, model, field, value)

    def __init__(self, route: ModelRoute, payload: dict, thinking: ThinkingChoice, keep: tuple[str, ...] = ()) -> None:
        self.place, self.thinking, self.keep = (route.base_url, route.model), thinking, keep
        self.payload = dict(payload)
        for field in SETTING_FIELDS:
            if field in self.payload and self._key(field) in self.refused:
                self._leave_out(field)

    @property
    def request(self) -> dict:
        return {**self.payload, **self.thinking.fields}

    def adapts(self, refusal: str) -> bool:
        """True when the request changed and is worth sending again."""
        field, at = self._named_first(refusal, [f for f in SETTING_FIELDS if f in self.payload and f not in self.keep])
        _, thinking_at = self._named_first(refusal, list(self.thinking.fields))
        if field is None or thinking_at < at:
            return self.thinking.step_down(refusal)
        if field == "temperature" and "top_p" in self.payload and self._place_of("top_p", refusal) is not None:
            field = "top_p"  # a model that takes only one of the two keeps the temperature
        if len(self.refused) >= self.MOST_REMEMBERED:
            self.refused.clear()
        self.refused.add(self._key(field))
        self._leave_out(field)
        return True

    def worked(self) -> None:
        self.thinking.worked()

    def _key(self, field: str) -> tuple:
        return (*self.place, field, repr(self.payload[field]))

    def _leave_out(self, field: str) -> None:
        value = self.payload.pop(field)
        other = "max_completion_tokens"  # the newer name of the reply length
        if (
            field == "max_tokens"
            and other not in self.payload
            and (*self.place, other, repr(value)) not in self.refused
        ):
            self.payload[other] = value

    @staticmethod
    def _place_of(field: str, refusal: str) -> int | None:
        found = re.search(rf"(?<!\w){re.escape(field)}(?!\w)", refusal)
        return found.start() if found else None

    @classmethod
    def _named_first(cls, refusal: str, fields: list[str]) -> tuple[str | None, float]:
        named = [(at, f) for f in fields if (at := cls._place_of(f, refusal)) is not None]
        at, field = min(named, default=(float("inf"), None))
        return field, at
