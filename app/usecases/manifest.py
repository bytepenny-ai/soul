"""The use-case template format: the slots a template needs, each filled by one of its connectors (see helpdesk.yaml).
Deployable templates add `settings`, `workflows`, `triggers` and `notes`. `[[ ... ]]` is filled at deploy time,
`{{ ... }}` at run time."""

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.usecases.dashboard_spec import DashboardSpec

NAME = re.compile(r"[a-z][a-z0-9_]*")


class SlotSpec(BaseModel):
    title: str
    required: bool = True
    connectors: list[str] = Field(default_factory=list)  # any one fills the slot, best first
    builtin: Literal["", "kv"] = ""  # Soul's own store is always offered
    driver: str = ""  # all have a driver in app/tickets
    adapter: str = ""  # all have an entry in usecases/adapters/<adapter>.yaml
    opt_in: bool = False  # only when the person picks a connection for it
    unlocks: list[str] = Field(default_factory=list)  # made only when this slot is used
    help: str = ""  # one sentence in the deploy form: what it adds
    none_label: str = ""  # the "not used" choice, like "Don't watch a mailbox"

    @model_validator(mode="after")
    def _something_fills_it(self) -> "SlotSpec":
        if not self.connectors and not self.builtin:
            raise ValueError("a slot needs connectors or a builtin store")
        return self


class ChoiceSpec(BaseModel):
    value: str  # may be empty: "none"
    label: str


class SettingPick(BaseModel):
    """The answer is picked from the slot connection's list (the connector's `picks`), when there is one: lists maps
    a connector to its list name (gitlab: projects)."""

    slot: str
    lists: dict[str, str]


class SettingSpec(BaseModel):
    """One question of the deploy form."""

    title: str
    help: str = ""
    placeholder: str = ""
    route: bool = False  # one of the organization's AI routes (a menu)
    multiline: bool = False  # a few lines of text (a text area)
    default: str = ""
    default_from: str = ""  # default: another setting's answer
    required: bool = True
    choices: list[ChoiceSpec] = Field(default_factory=list)  # a pick from a list instead of free text
    pick: SettingPick | None = None  # a pick from the service's list; typing still works
    needs_slot: str = ""  # asked only while this optional slot is used; required then means
    # required only while it is used


class TriggerSpec(BaseModel):
    workflow: str
    kind: Literal["schedule", "webhook", "poll", "workflow"]
    config: dict[str, Any] = Field(default_factory=dict)
    slot: str = ""  # made only when this opt-in slot is used


class EmailSpec(BaseModel):
    """An email the system sends: its editor name, when it goes out, and its {words}."""

    title: str
    description: str = ""
    placeholders: list[str] = Field(default_factory=list)


class UseCaseTemplate(BaseModel):
    template: str  # the id, same as the file name
    title: str
    description: str
    audience: str = ""  # who it is for, one line
    listed: bool = True  # false: hidden from the gallery (still being built)
    slots: dict[str, SlotSpec]
    settings: dict[str, SettingSpec] = Field(default_factory=dict)
    workflows: dict[str, dict[str, Any]] = Field(default_factory=dict)  # name -> a workflow definition
    workflow_titles: dict[str, str] = Field(default_factory=dict)  # name -> what it does
    triggers: list[TriggerSpec] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)  # told to the person after a deploy
    deploy_help: list[str] = Field(default_factory=list)  # deploy form help, one paragraph each
    emails: dict[str, EmailSpec] = Field(default_factory=dict)  # editable wording (mail_templates.py)
    dashboard: DashboardSpec | None = None  # the live view page (usecases/dashboard.py)
    public_chat: bool = False  # website chat: deploy gives a public widget id
    order: int = 100  # order on Ready-made systems: lower first, then file name

    @field_validator("template")
    @classmethod
    def _plain_name(cls, value: str) -> str:
        if not NAME.fullmatch(value):
            raise ValueError("the template id is lowercase letters, digits and underscores")
        return value

    @model_validator(mode="after")
    def _optional_parts_exist(self) -> "UseCaseTemplate":
        for key, slot in self.slots.items():
            if any(name not in self.workflows for name in slot.unlocks):
                raise ValueError(f"slot {key!r} unlocks a workflow that is not defined")
        if any(t.slot and t.slot not in self.slots for t in self.triggers):
            raise ValueError("a trigger names a slot that is not defined")
        if any(s.needs_slot and s.needs_slot not in self.slots for s in self.settings.values()):
            raise ValueError("a setting needs a slot that is not defined")
        return self

    @property
    def deployable(self) -> bool:
        return bool(self.workflows)
