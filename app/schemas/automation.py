"""Models for publishing, a user's own things (/api/me) and approvals."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.automation import Approval, PublishedWorkflow


class InputSpec(BaseModel):
    type: Literal["string", "number", "integer", "boolean", "object", "array"] = "string"
    required: bool = False
    description: str = ""
    default: Any = None


class PublishIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=2000)
    inputs: dict[str, InputSpec] = Field(default_factory=dict)
    as_tool: bool = False
    groups: list[str] = Field(default_factory=list)  # group ids; empty = everyone
    run_mode: Literal["any", "once_per_user", "once_for_group", "results_only"] = "any"
    limit_runs: int = Field(0, ge=0, le=10000)  # "any" only: per user per limit_per; 0 = none
    limit_per: Literal["hour", "day"] = "day"


class PublishedOut(BaseModel):
    workflow_name: str
    title: str
    description: str
    inputs: dict[str, InputSpec]
    as_tool: bool
    groups: list[str] | None = None
    tool_name: str | None = None
    run_mode: str = "any"
    limit_runs: int = 0
    limit_per: str = "day"
    next_run_at: datetime | None = None  # at the limit: when it reopens
    personal: list[str] = []  # services used with the runner's account ("@me")
    updated_at: datetime

    @classmethod
    def of(
        cls,
        published: PublishedWorkflow,
        tool_name: str | None = None,
        next_run_at: datetime | None = None,
        personal: list[str] | None = None,
    ) -> "PublishedOut":
        tool = tool_name if published.as_tool else None
        return cls.model_validate(
            {**vars(published), "tool_name": tool, "next_run_at": next_run_at, "personal": personal or []}
        )


class MyRunIn(BaseModel):
    workflow: str
    input: dict[str, Any] = Field(default_factory=dict)


class ApprovalOut(BaseModel):
    id: str
    run_id: str
    tool: str
    arguments: dict[str, Any]
    status: str
    for_admins: bool
    decided_by: str | None
    decided_at: datetime | None
    note: str
    created_at: datetime

    @classmethod
    def of(cls, approval: Approval) -> "ApprovalOut":
        return cls.model_validate({**vars(approval), "for_admins": approval.requested_for is None})


class AdminApprovalOut(ApprovalOut):
    """The admins' inbox: also whom it waits for (user id; None: any admin) and the workflow."""

    waiting_for: str | None
    workflow: str | None


class DecisionIn(BaseModel):
    note: str = Field("", max_length=1000)


class MyOAuthStartIn(BaseModel):
    connector: str
    name: str = Field(min_length=1, max_length=200)
    redirect_uri: str = Field(pattern=r"^https?://\S+$", max_length=500)
    extra: dict[str, str] = Field(default_factory=dict)


class ScheduleIn(BaseModel):
    workflow: str
    cron: str
    timezone: str = "UTC"
    input: dict[str, Any] = Field(default_factory=dict)


class ToolOut(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]
    title: str = ""  # the workflow's title (a / command in chats); "" for MCP tools


class ToolCallIn(BaseModel):
    name: str = Field(max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolCallOut(BaseModel):
    text: str
    is_error: bool
