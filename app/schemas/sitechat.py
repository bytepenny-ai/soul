"""The website chat agent's API."""

from typing import Any

from pydantic import BaseModel, Field


class ChatIn(BaseModel):
    conversation: str = Field(min_length=8, max_length=64)  # the widget's random id
    page: str = Field("", max_length=2000)
    messages: list[dict[str, Any]] = Field(max_length=200)
    bot_token: str = Field("", max_length=4096)  # Turnstile token, with the bot check


class ChatOut(BaseModel):
    reply: str


class HandoffIn(BaseModel):
    conversation: str = Field(min_length=8, max_length=64)
    page: str = Field("", max_length=2000)
    name: str = Field("", max_length=200)
    email: str = Field(max_length=200)
    message: str = Field(min_length=1, max_length=2000)
    transcript: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    bot_token: str = Field("", max_length=4096)


class WidgetOut(BaseModel):
    """What the widget shows before the first message."""

    bot_name: str
    welcome: str
    language: str
    bot_check_site_key: str = ""  # Turnstile site key ("" when off)


class SectionIn(BaseModel):
    id: str = Field("", max_length=60)
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=120_000)


class SectionOut(BaseModel):
    id: str
    title: str
    text: str
    source: str
    updated_at: str


class KnowledgeOut(BaseModel):
    sections: list[SectionOut]
    used_bytes: int
    max_bytes: int


class ImportIn(BaseModel):
    url: str = Field(pattern=r"^https?://\S+$", max_length=2000)


class EmbedOut(BaseModel):
    public_id: str | None  # None until deployed
