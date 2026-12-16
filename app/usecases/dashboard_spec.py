"""A template's dashboard: what to list, how to read a row, number tiles and row actions, read through connector
actions. `[[ ... ]]` is filled at read time; `{{ row_id }}` and `{{ form.x }}` when an action runs."""

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class DashSource(BaseModel):
    use: str  # a list action, like gitlab.list_issues
    connection: str  # a slot of the template
    with_: dict[str, Any] = Field(default_factory=dict, alias="with")
    model_config = {"populate_by_name": True}


class DashColumn(BaseModel):
    """One row value from the list item: by field, by label prefix, or by a pattern over a text field."""

    key: str
    title: str
    field: str = ""  # the item's field, like iid
    label_prefix: str = ""  # the label with this prefix, without it (Status::Waiting -> Waiting)
    regex: str = ""  # with field: the pattern's first group
    default: str = ""
    kind: Literal["text", "status", "date", "due", "money", "link", "hidden"] = "text"  # due: a date, red when past
    closed_value: str = ""  # value for a closed row ("Closed")


class DashTile(BaseModel):
    title: str
    column: str
    values: list[str]  # rows with one of these are counted
    tone: Literal["plain", "good", "warn", "bad"] = "plain"
    sum: str = ""  # numbers to add up for counted rows


class DashField(BaseModel):
    name: str
    label: str
    type: Literal["text", "textarea", "richtext", "email", "date", "number", "select"] = "text"  # richtext: Markdown
    required: bool = True
    choices: list[str] = Field(default_factory=list)  # select options; may use [[ settings.x ]]
    choice_labels: dict[str, str] = Field(default_factory=dict)  # a choice's label
    default: str = ""


class DashAction(BaseModel):
    key: str
    title: str
    workflow: str  # the workflow it runs
    input: dict[str, Any]  # input, templates over row_id and form
    fields: list[DashField] = Field(default_factory=list)  # asked first (a reply's text)
    on_rows: list[str] = Field(default_factory=list)  # required statuses; empty: any
    requires: list[str] = Field(default_factory=list)  # columns that must not be empty
    row_action: bool = True  # on a row; false: a dashboard button
    confirm: str = ""
    kind: Literal["primary", "plain", "danger"] = "plain"


class DashDetail(BaseModel):
    use: str  # lists the row's history (comments)
    connection: str
    with_: dict[str, Any] = Field(default_factory=dict, alias="with")  # may use {{ row_id }}
    text_field: str = "body"
    who_field: str = "author.name"
    when_field: str = "created_at"
    skip_if_true: str = ""  # items with this field true are hidden
    body_columns: list[str] = Field(default_factory=list)  # row columns above the history
    id_field: str = "id"  # the item's own id
    editable_field: str = ""  # with editable_values: items with one of these can be edited and deleted
    editable_values: list[str] = Field(default_factory=list)
    edit_workflow: str = ""  # input {id, note_id, text}
    delete_workflow: str = ""  # input {id, note_id}
    model_config = {"populate_by_name": True}


class DashboardSpec(BaseModel):
    source: DashSource
    columns: list[DashColumn]
    id_column: str = "id"
    status_column: str = "status"
    card_lines: list[str] = Field(default_factory=list)  # board card columns (empty: ticket layout)
    notice_field: str = ""  # texts shown once above the list (a stale price)
    statuses: list[str] = Field(default_factory=list)  # filter chips, in order
    tiles: list[DashTile] = Field(default_factory=list)
    detail: DashDetail | None = None
    actions: list[DashAction] = Field(default_factory=list)

    @model_validator(mode="after")
    def _known_columns(self) -> "DashboardSpec":
        keys = {c.key for c in self.columns}
        notice = [self.notice_field] if self.notice_field else []
        for name in (self.id_column, self.status_column, *(t.column for t in self.tiles), *notice):
            if name not in keys:
                raise ValueError(f"the dashboard names a column {name!r} that is not defined")
        if len({c.key for c in self.columns}) != len(self.columns):
            raise ValueError("column keys must be unique")
        return self
