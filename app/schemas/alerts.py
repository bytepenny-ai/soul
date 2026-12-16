"""Shapes of /api/alerts."""

from datetime import datetime

from pydantic import BaseModel, Field


class AlertOut(BaseModel):
    seq: int
    tenant_id: str
    kind: str
    title: str
    text: str
    subject: str
    run_id: str | None
    read: bool
    at: datetime


class AlertListOut(BaseModel):
    alerts: list[AlertOut]
    unread: int


class AlertReadIn(BaseModel):
    upto: int = Field(ge=0)  # marks this and older alerts read


class AlertSettingsBody(BaseModel):
    run_failed: bool = True
    budget: bool = True
    budget_percent: int = Field(80, ge=0, le=99)  # 0: only when a budget is used up
    email: bool = True


class AlertFeedOut(AlertOut):
    email: bool  # email alerts to admins
