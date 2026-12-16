from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ConnectorChoice(BaseModel):
    connector: str
    title: str
    connected: bool  # has a working connection, or needs none
    no_account: bool = False  # needs no login, so always usable


class SlotFit(BaseModel):
    key: str
    title: str
    required: bool
    state: Literal["ready", "fillable", "missing"]
    choices: list[ConnectorChoice]


class UseCaseFit(BaseModel):
    template: str
    title: str
    description: str
    audience: str
    status: Literal["ready", "needs_connection", "missing"]  # required slots only
    slots: list[SlotFit]
    deployable: bool = False  # has workflows to deploy
    deployed: bool = False  # deployed here


class OptionOut(BaseModel):
    value: str
    label: str


class SettingOut(BaseModel):
    key: str
    title: str
    help: str
    placeholder: str
    multiline: bool = False  # the form shows a text area
    route: bool = False  # a menu of AI routes
    default: str
    required: bool
    choices: list[OptionOut] = []  # a pick from a list (menu)
    pick: dict | None = None  # {slot, lists}: a menu from the service (/connections/{id}/picks)
    needs_slot: str = ""  # only while this slot is used


class ConnectionChoice(BaseModel):
    id: str
    name: str
    connector: str


class ChoiceOut(BaseModel):
    slot: str
    title: str
    connections: list[ConnectionChoice]  # working connections that can fill it
    current: str | None = None  # the connection used now
    opt_in: bool = False  # optional: "not used" first, nothing chosen by itself
    required: bool = True
    help: str = ""
    none_label: str = ""
    connectors: list[str] = []  # services that can fill it


class DeployFormOut(BaseModel):
    """The deploy form: questions (with last answers) and connections for each slot."""

    template: str
    title: str
    settings: list[SettingOut]
    values: dict[str, str]
    slots: list[ChoiceOut]
    deployed: bool
    help: list[str] = []  # paragraphs for the help icon
    groups: list[str] = []  # teams using it (PUT /api/systems/<template>/groups)


class DeployIn(BaseModel):
    settings: dict[str, str] = {}
    connections: dict[str, str] = {}  # slot -> connection id; omitted when only one


class TriggerMade(BaseModel):
    id: str
    workflow: str
    kind: str
    webhook_path: str | None = None  # shown once: only a hash is kept


class WebhookOut(BaseModel):
    webhook_path: str  # shown once: holds the webhook secret


class DeployedOut(BaseModel):
    id: str
    template: str
    title: str
    workflows: list[str]
    triggers: list[TriggerMade]
    notes: list[str]
    updated: bool = False  # redeployed: updated in place, same webhook address


class WorkflowHealth(BaseModel):
    name: str
    title: str = ""  # what it does (workflow_titles)
    runs_24h: int
    failed_24h: int
    last_status: str | None = None  # of its latest run
    last_at: datetime | None = None
    last_error: str | None = None


class TriggerHealth(BaseModel):
    workflow: str
    kind: str
    enabled: bool
    last_error: str | None = None
    next_run_at: datetime | None = None


class ConnectionHealth(BaseModel):
    slot: str
    name: str
    connector: str
    status: str  # active, or what is wrong


class RunLine(BaseModel):
    id: str
    workflow: str
    status: str
    at: datetime | None = None
    error: str | None = None


class MemberOf(BaseModel):
    template: str
    title: str


class MembershipOut(BaseModel):
    """Which deployed system each workflow and trigger belongs to (one cheap read, for list pills)."""

    workflows: dict[str, MemberOf]  # by workflow name
    triggers: dict[str, MemberOf]  # by trigger id


class SystemOut(BaseModel):
    """One deployed system for the overview, any template."""

    template: str
    title: str
    deployed_at: datetime
    health: Literal["ok", "attention", "failing"]
    reasons: list[str]  # why it isn't ok
    workflows: list[WorkflowHealth]
    triggers: list[TriggerHealth]
    connections: list[ConnectionHealth]
    recent_runs: list[RunLine]
    dashboard: bool = False  # has a dashboard page
    groups: list[str] = []  # teams that use it ("*": all); none: admins and builders
