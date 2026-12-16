"""The WhatsApp chat agent's API."""

from typing import Any

from pydantic import BaseModel, Field


class VerifyOut(BaseModel):
    challenge: str


class WebhookIn(BaseModel):
    """Meta's call as Soul Cloud got it: raw body (base64, so the signature matches) and signature."""

    body: str = Field(max_length=400_000)
    signature: str = Field("", max_length=200)


class WebhookOut(BaseModel):
    taken: int  # messages being answered


class SetupOut(BaseModel):
    public_id: str | None  # None until deployed
    verify_token: str | None
    has_app_secret: bool


class AppSecretIn(BaseModel):
    secret: str = Field(min_length=16, max_length=200, pattern=r"^[A-Za-z0-9]+$")


class TryIn(BaseModel):
    conversation: str = Field(min_length=8, max_length=64)
    messages: list[dict[str, Any]] = Field(max_length=200)


class TryOut(BaseModel):
    reply: str
    handed_off: bool  # on WhatsApp the team would be told now
