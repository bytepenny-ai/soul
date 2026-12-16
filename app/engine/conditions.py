"""A step's `when`: run only if a condition holds. Values are templates, comparing earlier results (or the loop's
{{ item }}) with a fixed value.

when: {value: "{{ item.text }}", op: contains, to: "urgent"}
when: {all: [{value: "{{ steps.find.output.count }}", op: greater_than, to: 0}, {...}]}   # or any: [...]
"""

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.templating import Template, TemplateError

Operator = Literal[
    "equals",
    "not_equals",
    "contains",
    "not_contains",
    "starts_with",
    "greater_than",
    "less_than",
    "is_empty",
    "not_empty",
    "is_true",
    "is_false",
]
NO_OPERAND = {"is_empty", "not_empty", "is_true", "is_false"}


class Condition(BaseModel):
    value: Any
    op: Operator = "not_empty"
    to: Any = None

    @model_validator(mode="after")
    def _operand(self) -> "Condition":
        if self.op not in NO_OPERAND and self.to is None:
            raise ValueError(f"The condition {self.op!r} needs a value to compare with (to)")
        return self

    def holds(self, scope: dict) -> bool:
        """A missing value counts as empty: "contains" is false, "is_empty" true."""
        return self._compare(self._read(self.value, scope), self._read(self.to, scope))

    @staticmethod
    def _read(value: Any, scope: dict) -> Any:
        try:
            return Template.render(value, scope)
        except TemplateError:
            return None

    def _compare(self, value: Any, other: Any) -> bool:
        if self.op in ("is_empty", "not_empty"):
            empty = value is None or value == "" or (isinstance(value, (list, dict)) and not value)
            return empty if self.op == "is_empty" else not empty
        if self.op in ("is_true", "is_false"):
            truth = value is True or str(value).strip().lower() in ("true", "yes", "1")
            return truth if self.op == "is_true" else not truth
        if self.op in ("equals", "not_equals"):
            same = value == other or str(value) == str(other)
            return same if self.op == "equals" else not same
        if self.op in ("contains", "not_contains"):
            found = self._contains(value, other)
            return found if self.op == "contains" else not found
        if self.op == "starts_with":
            return str(value).lower().startswith(str(other).lower())
        left, right = self._number(value), self._number(other)
        if left is None or right is None:
            return False
        return left > right if self.op == "greater_than" else left < right

    @staticmethod
    def _contains(value: Any, other: Any) -> bool:
        if isinstance(value, list):
            return other in value or str(other) in [str(v) for v in value]
        if isinstance(value, dict):
            return str(other) in value
        return str(other).lower() in ("" if value is None else str(value)).lower()  # text: ignores case

    @staticmethod
    def _number(value: Any) -> float | None:
        if isinstance(value, bool):
            return None
        try:
            return float(len(value) if isinstance(value, (list, dict)) else value)  # lists compare by length
        except (TypeError, ValueError):
            return None


class ConditionGroup(BaseModel):
    all: list[Condition] = Field(default_factory=list)
    any: list[Condition] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_kind(self) -> "ConditionGroup":
        if bool(self.all) == bool(self.any):
            raise ValueError("A condition group has either all: [...] or any: [...]")
        return self

    def holds(self, scope: dict) -> bool:
        if self.all:
            return all(c.holds(scope) for c in self.all)
        return any(c.holds(scope) for c in self.any)


When = Condition | ConditionGroup
