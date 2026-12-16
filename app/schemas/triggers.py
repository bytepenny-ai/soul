"""Trigger models. A webhook's token appears once, in TriggerCreatedOut.webhook_path."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.triggers import Trigger


class TriggerIn(BaseModel):
    workflow: str = Field(min_length=1, max_length=200)
    kind: Literal["schedule", "webhook", "poll", "workflow"]
    config: dict[str, Any] = Field(default_factory=dict)
    groups: list[str] = Field(default_factory=list, max_length=200)  # who sees runs; "*" = everyone


class TriggerUpdateIn(BaseModel):
    workflow: str = Field(min_length=1, max_length=200)
    config: dict[str, Any] = Field(default_factory=dict)
    groups: list[str] = Field(default_factory=list, max_length=200)


class TriggerOut(BaseModel):
    id: str
    workflow_name: str
    kind: str
    config: dict[str, Any]
    enabled: bool
    next_run_at: datetime | None
    last_error: str | None
    owner_id: str | None = None
    groups: list[str] | None = None
    created_at: datetime

    @classmethod
    def of(cls, trigger: Trigger) -> "TriggerOut":
        return cls.model_validate({k: v for k, v in vars(trigger).items() if k in cls.model_fields})


class TriggerCreatedOut(BaseModel):
    trigger: TriggerOut
    webhook_path: str | None = None  # shown once: only a hash is kept
    note: str = "A webhook's address is shown once. Outside services post JSON to Soul's address plus this path."


class WebhookAcceptedOut(BaseModel):
    run_id: str
