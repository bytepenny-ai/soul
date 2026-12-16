"""The AI helper's API: knowledge, and checking drafts without saving."""

from typing import Any

from pydantic import BaseModel, Field


class RecipeOut(BaseModel):
    title: str
    text: str


class KnowledgeOut(BaseModel):
    guide: str
    recipes: list[RecipeOut]


class DraftIn(BaseModel):
    definition: Any
    trigger: dict[str, Any] | None = None  # {"kind": ..., "config": {...}}


class DraftCheckOut(BaseModel):
    problems: list[str]  # empty: savable as is


class HelperChatIn(BaseModel):
    """One helper model call via the gateway on the admin's chosen route."""

    route: str = Field(min_length=1, max_length=200)
    messages: list[dict[str, Any]] = Field(min_length=1, max_length=40)
    temperature: float | None = Field(None, ge=0, le=2)  # None: model default
    max_tokens: int = Field(3072, ge=1, le=16000)


class HelperChatOut(BaseModel):
    text: str
    route: str


class HelperUsageIn(BaseModel):
    """Usage of a helper answer from pAIring's own engine: counted, not priced."""

    model: str = Field(max_length=80)
    input_tokens: int = Field(ge=0, le=10_000_000)
    output_tokens: int = Field(ge=0, le=10_000_000)
    ok: bool = True
