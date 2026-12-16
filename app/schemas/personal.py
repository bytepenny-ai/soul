"""/api/me/personal: a user's own automations."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class PersonalParamOut(BaseModel):
    name: str
    type: str
    required: bool
    default: Any = None
    description: str = ""


class PersonalActionOut(BaseModel):
    name: str
    title: str
    description: str = ""
    params: list[PersonalParamOut]


class PersonalServiceOut(BaseModel):
    """A service with the user's own account connected, and what automations can do there."""

    connector: str
    title: str
    actions: list[PersonalActionOut]


class ScheduleSpec(BaseModel):
    cron: str = Field(min_length=9, max_length=100)
    timezone: str = Field("UTC", max_length=64)


class ThenIn(BaseModel):
    """A second action after the first, on the same person's connection."""

    connector: str = Field(min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    # param -> text before the first action's result (the param becomes text plus result)
    result_in: dict[str, str] = Field(default_factory=dict, max_length=20)


class PersonalIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    connector: str = Field(min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    then: ThenIn | None = None  # optional second action using the first one's result
    schedule: ScheduleSpec | None = None  # none: only run by hand


class PersonalThenOut(BaseModel):
    connector: str
    action: str
    action_title: str
    params: dict[str, Any]
    result_in: dict[str, str]


class PersonalScheduleOut(BaseModel):
    id: str
    cron: str
    timezone: str
    next_run_at: datetime | None = None
    last_error: str | None = None


class PersonalOut(BaseModel):
    name: str
    title: str
    connector: str
    action: str
    action_title: str
    params: dict[str, Any]
    then: PersonalThenOut | None = None
    schedule: PersonalScheduleOut | None = None
    created_at: datetime
