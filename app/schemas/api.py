"""HTTP API request and response models. Secrets go in, never out: no response model has a secret field."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.runs import RunStatus, StepStatus
from app.vault.key_store import VaultState


class HealthOut(BaseModel):
    status: str
    version: str
    vault: VaultState


class VaultStateOut(BaseModel):
    state: VaultState


class VaultInitIn(BaseModel):
    passphrase: str = Field(min_length=12, max_length=1000)


class VaultInitOut(BaseModel):
    state: VaultState
    recovery_key: str
    note: str = "Shown once. Print it and keep it offline: it is the only way back if the passphrase is lost."


class VaultUnsealIn(BaseModel):
    passphrase: str | None = Field(None, max_length=1000)
    recovery_key: str | None = Field(None, max_length=200)


class VaultPassphraseIn(BaseModel):
    new_passphrase: str = Field(min_length=12, max_length=1000)


class ActionOut(BaseModel):
    key: str
    title: str
    params: dict[str, Any]
    returns: str = "other"  # "list": a list of items (for_each)
    item_fields: dict[str, str] = {}  # for "list": an item's main fields


class BuiltinActionOut(BaseModel):
    key: str
    title: str
    about: str = ""
    gives: str = ""
    outputs: dict[str, str] = {}  # outputs: name -> meaning
    returns: str = "other"
    params: dict[str, Any]


class BuiltinGroupOut(BaseModel):
    group: str
    title: str
    account: str  # none | store | ticket | mailbox
    account_help: str = ""
    actions: list[BuiltinActionOut]


class PickOut(BaseModel):
    name: str  # list name (GET /connections/{id}/picks/{name})
    title: str  # like "List my projects"


class ConnectorOut(BaseModel):
    connector: str
    title: str
    description: str
    auth: str
    secret_fields: list[str]
    plain_fields: list[str]  # non-secret fields (plain text in forms)
    choices: dict[str, list[str]] = {}  # fields with a fixed set of values
    labels: dict[str, str] = {}  # field -> label in forms
    actions: list[ActionOut]
    help: list[str] = []  # how to get the login
    help_url: str = ""
    picks: list[PickOut] = []  # menus its connections offer


class ConnectionIn(BaseModel):
    connector: str
    name: str = Field(min_length=1, max_length=200)
    secret: dict[str, str]


class ConnectionUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    secret: dict[str, str] | None = None  # None: keep the saved secret


class ConnectionTestIn(BaseModel):
    """A login from the connect form, tested before saving."""

    secret: dict[str, str]


class ConnectionCheckOut(BaseModel):
    """The Test button's answer: does the login work, and whose is it."""

    ok: bool
    message: str
    access: list[dict[str, Any]] = []  # what the login reaches: title, actions, status, note


class ConnectionOut(BaseModel):
    id: str
    connector: str
    name: str
    status: str
    owner_id: str | None = None  # a personal connection; None: the company's
    meta: dict[str, Any] | None = None  # non-secret details (provider, plain fields)
    created_at: datetime
    updated_at: datetime


class OAuthStartIn(BaseModel):
    connector: str
    name: str = Field(min_length=1, max_length=200)
    client_id: str = Field(min_length=1, max_length=500)
    client_secret: str = Field(min_length=1, max_length=1000)
    extra: dict[str, str] = Field(default_factory=dict)  # the connector's extra_fields
    redirect_uri: str = Field(pattern=r"^https?://\S+$", max_length=500)


class OAuthStartOut(BaseModel):
    connection: ConnectionOut
    authorize_url: str


class OAuthFinishIn(BaseModel):
    state: str = Field(max_length=200)
    code: str = Field(max_length=4000)


class WorkflowIn(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"^[\w .\-]+$")
    definition: dict[str, Any]


class WorkflowOut(BaseModel):
    id: str
    workflow_name: str
    version: int
    definition: dict[str, Any]
    created_at: datetime


class RunStartIn(BaseModel):
    workflow: str
    input: dict[str, Any] = Field(default_factory=dict)


class RunReplayIn(BaseModel):
    from_step: str


class RunOut(BaseModel):
    id: str
    workflow_version_id: str
    status: RunStatus
    input: dict[str, Any]
    output: Any = None
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class FoundRunOut(RunOut):
    workflow: str
    version: int
    started_by: str | None = None


class RunPageOut(BaseModel):
    """One page of runs, newest first. next_before: for the older page (None: oldest)."""

    runs: list[FoundRunOut]
    next_before: str | None
    total: int


class StepOut(BaseModel):
    step_key: str
    attempt: int
    status: StepStatus
    input: dict[str, Any]
    output: Any = None
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class RunDetailOut(BaseModel):
    run: RunOut
    steps: list[StepOut]
    # The workflow version this run used (pAIring summarizes it).
    workflow: str | None = None
    version: int | None = None
    definition: dict[str, Any] | None = None


class AuditEventOut(BaseModel):
    seq: int
    id: str
    actor: str
    action: str
    target: str
    detail: dict[str, Any]
    at: datetime
    prev_hash: str
    hash: str


class AuditOut(BaseModel):
    """One page, newest first. next_before: seq for the older page (None: oldest)."""

    events: list[AuditEventOut]
    next_before: int | None
    total: int  # entries matching the filters


class AuditVerifyOut(BaseModel):
    ok: bool
    first_break: int | None  # seq of the first non-matching entry
    checked: int
    from_seq: int  # archived up to here; checks start after


class AuditRetentionIn(BaseModel):
    days: int = Field(ge=0, le=36500)  # 0: keep forever


class AuditArchiveOut(BaseModel):
    name: str
    bytes: int


class AuditRetentionOut(BaseModel):
    retention_days: int
    archived: int  # entries archived so far
    pruned_at: datetime | None
    from_seq: int
    archives: list[AuditArchiveOut]


class AutoUnsealIn(BaseModel):
    kind: Literal["key_file", "transit", "aws_kms"]
    region: str = Field("", max_length=40, pattern=r"^[a-z0-9-]*$")  # aws_kms: like eu-central-1
    key_id: str = Field("", max_length=300)  # aws_kms: key id, ARN or alias
    address: str = Field("", max_length=500)  # transit: the OpenBao / Vault address
    key_name: str = Field("", max_length=200)  # transit: the transit key
    mount: str = Field("transit", max_length=100)


class AutoUnsealOut(BaseModel):
    kind: str | None  # None: off
    config: dict[str, Any]
    key_file: str  # this node's key file
    key_file_here: bool
    transit_token_here: bool  # SOUL_TRANSIT_TOKEN is set here
    kms_credentials_here: bool = False  # AWS credentials present (IAM role or env keys)
    kms_credentials_source: str = ""  # role or keys


class NodeOut(BaseModel):
    id: str
    address: str
    vault_state: VaultState
    version: str
    online: bool
    started_at: datetime
    last_seen: datetime
