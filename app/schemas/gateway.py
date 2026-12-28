"""AI gateway admin models. A gateway key's value appears once, in GatewayKeyCreatedOut."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class RouteSettingsIn(BaseModel):
    """A route's AI settings; None: the model's default. The service gets only those it takes."""

    temperature: float | None = Field(None, ge=0, le=2)
    top_p: float | None = Field(None, ge=0, le=1)
    top_k: int | None = Field(None, ge=1, le=500)
    repeat_penalty: float | None = Field(None, ge=0, le=2)
    presence_penalty: float | None = Field(None, ge=-2, le=2)
    frequency_penalty: float | None = Field(None, ge=-2, le=2)
    max_tokens: int | None = Field(None, ge=1, le=200_000)  # reply length
    seed: int | None = Field(None, ge=0, le=2**31 - 1)


class RouteIn(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[\w.:/\-]+$")
    provider: Literal["openai_compatible", "anthropic", "azure_openai"]
    base_url: str = Field("", pattern=r"^(https?://\S+)?$", max_length=500)  # "": the provider key's address
    model: str = Field(min_length=1, max_length=200)
    connection_id: str | None = None
    fallbacks: list[str] = Field(default_factory=list)
    price_in: float = Field(0, ge=0)
    price_out: float = Field(0, ge=0)
    monthly_budget_usd: float = Field(0, ge=0)  # 0 = none; used up: fallbacks are tried
    keeps_data_local: bool = False  # on company servers (local-only keys may use it)
    skip_personal_data: bool = False  # personal data goes to the fallbacks
    personal_data_no_backup: Literal["hide", "refuse"] = "hide"  # no fallback takes it: mask and send, or refuse
    redact_pii: bool = False
    enabled: bool = True
    extra_urls: list[str] = Field(default_factory=list, max_length=50)  # more addresses of the same model
    cache_minutes: int = Field(0, ge=0, le=1440)  # cache identical requests (0 = off, up to a day)
    block_prompt_attacks: bool = False  # refuse injection attempts
    attacks_by_meaning: bool = False  # also reworded ones, by meaning
    guard_when_down: Literal["continue", "stop"] = "continue"  # Soul Guard down: go on unchecked, or skip
    blocked_reply: Literal["error", "reply"] = "error"  # reply: answer with a rephrase note
    unchecked_prompts: Literal["send", "skip"] = "send"  # with attacks_by_meaning: a prompt not fully checked
    meaning_strictness: Literal["lenient", "relaxed", "balanced", "strict"] = "balanced"  # how readily, by meaning
    max_prompt_tokens: int = Field(0, ge=0, le=1_000_000)  # newest message limit (tokens); 0: none
    thinking: bool = False  # let the model think first: better on hard tasks, can take minutes
    settings: RouteSettingsIn = Field(default_factory=RouteSettingsIn)

    @field_validator("settings", mode="before")
    @classmethod
    def _none_saved(cls, settings: object) -> object:
        return {} if settings is None else settings  # routes made before these settings

    @field_validator("extra_urls")
    @classmethod
    def _urls(cls, urls: list[str] | None) -> list[str] | None:
        bad = [u for u in urls or [] if not u.startswith(("http://", "https://"))]
        if bad:
            raise ValueError(f"Not addresses: {bad}")
        return urls

    @model_validator(mode="after")
    def _address_or_key(self) -> "RouteIn":
        if not self.base_url and not self.connection_id:
            raise ValueError("Give the route an address, or a provider key to take it from")
        return self


class RouteOut(RouteIn):
    extra_urls: list[str] | None = None
    id: str
    created_at: datetime
    platform_key: bool = False  # Soul Cloud: on a platform key at its offer's price


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    routes: list[str] = Field(default_factory=list)
    monthly_budget_usd: float = Field(0, ge=0)
    requests_per_minute: int = Field(0, ge=0)
    local_only: bool = False  # only routes keeping data on company servers
    workflows: bool = False  # may run workflows published via /v1/workflows


class KeyUpdateIn(KeyIn):
    enabled: bool = True


class KeyOut(KeyIn):
    id: str
    enabled: bool
    owner_id: str | None = None  # the user it belongs to
    owner_name: str | None = None
    created_at: datetime
    spent_this_month_usd: float = 0


class KeyCreatedOut(BaseModel):
    key: KeyOut
    secret: str
    note: str = "Shown once: Soul keeps only a hash. Apps send it as Authorization: Bearer <key> to /v1."


class RouteUsageOut(BaseModel):
    route: str
    requests: int
    failures: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cached: int = 0  # of requests: from the route's cache


class SourceUsageOut(BaseModel):
    """Usage of one call source: "chats", "helper", "workflows", "apps" or "other"."""

    source: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


class UsageOut(BaseModel):
    days: int
    total_usd: float
    routes: list[RouteUsageOut]
    sources: list[SourceUsageOut] = []


class PersonUsageOut(BaseModel):
    """One person's AI calls besides chats; user_id None: nobody's own (website chat, systems, webhooks)."""

    user_id: str | None
    requests: int
    input_tokens: int
    output_tokens: int


class UsageByPersonOut(BaseModel):
    days: int
    people: list[PersonUsageOut]


class UsagePlaceOut(BaseModel):
    """Where AI was used: a source as in SourceUsageOut, or "system" with the ready system's title."""

    source: str
    title: str
    requests: int
    input_tokens: int
    output_tokens: int


class UsagePlacesOut(BaseModel):
    days: int
    places: list[UsagePlaceOut]


class UsagePointOut(BaseModel):
    """Every AI call of one hour, day or month (UTC)."""

    at: datetime  # its start
    requests: int
    input_tokens: int
    output_tokens: int


class UsageOverTimeOut(BaseModel):
    days: int
    points: list[UsagePointOut]  # oldest first; those without calls are left out


class RouteBudgetOut(BaseModel):
    route: str
    monthly_budget_usd: float
    spent_this_month_usd: float


class WorkflowBudgetIn(BaseModel):
    monthly_usd: float = Field(0, ge=0)  # 0 = no limit
    per_run_usd: float = Field(0, ge=0)
    local_only: bool = False  # only routes keeping data on company servers


class WorkflowBudgetOut(WorkflowBudgetIn):
    workflow: str
    spent_this_month_usd: float


class WorkflowBudgetPageOut(BaseModel):
    """One page of workflow budgets, with the header totals."""

    total: int  # matching the search and filter
    all_total: int  # every workflow
    limited_total: int  # of those: with a limit
    spent_this_month_usd: float  # all of them together
    items: list[WorkflowBudgetOut]


class BudgetsOut(BaseModel):
    """Soul's own AI use: each route's and workflow's limit and this month's spend (UTC)."""

    routes: list[RouteBudgetOut]
    workflows: list[WorkflowBudgetOut]


class OfferIn(BaseModel):
    """Soul Cloud: a model on a platform provider key that organizations may use (ModelOffer)."""

    connection_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    model: str = Field(min_length=1, max_length=200)
    price_in: float = Field(0, ge=0, le=10_000)  # USD per million tokens
    price_out: float = Field(0, ge=0, le=10_000)
    price_cached: float | None = Field(None, ge=0, le=10_000)  # None: a tenth of price_in
    cost_in: float = Field(0, ge=0, le=10_000)  # provider's charge (price = cost + margin)
    cost_out: float = Field(0, ge=0, le=10_000)
    cost_cached: float = Field(0, ge=0, le=10_000)
    enabled: bool = True
    is_default: bool = False  # new organizations get a route to it
    route_name: str = Field("", max_length=100, pattern=r"^([\w.:/\-]+)?$")  # route name; "": the provider's


class OfferOut(OfferIn):
    id: str
    provider: str
    provider_title: str
    kind: str  # route provider kind (openai_compatible, anthropic...)
    created_at: datetime
