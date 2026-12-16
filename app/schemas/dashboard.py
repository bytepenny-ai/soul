"""What a system's dashboard page needs."""

from datetime import datetime

from pydantic import BaseModel, Field


class ColumnOut(BaseModel):
    key: str
    title: str
    kind: str


class TileOut(BaseModel):
    title: str
    count: int
    tone: str
    values: list[str] = Field(default_factory=list)  # counted statuses, for click filters
    total: float | None = None  # the summed column, when asked


class FieldOut(BaseModel):
    name: str
    label: str
    type: str
    required: bool
    choices: list[str] = Field(default_factory=list)
    choice_labels: dict[str, str] = Field(default_factory=dict)
    default: str = ""


class ActionOut(BaseModel):
    key: str
    title: str
    kind: str
    fields: list[FieldOut]
    on_rows: list[str]
    requires: list[str]
    row_action: bool
    confirm: str


class DashboardOut(BaseModel):
    template: str
    title: str
    columns: list[ColumnOut]
    id_column: str
    status_column: str
    card_lines: list[str] = []
    statuses: list[str]
    tiles: list[TileOut]
    rows: list[dict[str, str]]
    actions: list[ActionOut]
    has_detail: bool
    refreshed_at: datetime
    truncated: bool = False  # as many rows as asked: maybe more
    has_emails: bool = False  # has editable email wording
    has_webhook: bool = False  # items can arrive via a web address
    notices: list[str] = Field(default_factory=list)  # list notes, each shown once


class HistoryLine(BaseModel):
    who: str
    when: str
    text: str
    id: str = ""
    editable: bool = False  # a team note: editable


class LineEditIn(BaseModel):
    text: str = Field("", max_length=4000)


class RowDetailOut(BaseModel):
    row: dict[str, str]
    history: list[HistoryLine]


class ActionIn(BaseModel):
    row_id: str = Field("", max_length=64, pattern=r"^[\w.\-]*$")
    form: dict[str, str] = Field(default_factory=dict)


class ActionStartedOut(BaseModel):
    run_id: str
    workflow: str
