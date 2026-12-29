"""The AI gateway's records: model routes, gateway keys and the usage ledger (gateway/)."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from app.domain.ids import new_id, utcnow

ProviderKind = Literal["openai_compatible", "anthropic"]


@dataclass
class ModelRoute:
    """A model name apps ask for, and where it goes. fallbacks: tried in order when the provider fails."""

    tenant_id: str
    name: str  # what people and workflows write, e.g. "fast"; apps may send the id instead
    provider: str  # ProviderKind
    base_url: str  # e.g. http://127.0.0.1:8080/v1 (llama.cpp)
    model: str  # the provider's own model name
    connection_id: str | None = None  # the provider's API key (a vault connection)
    fallbacks: list[str] = field(default_factory=list)
    price_in: float = 0.0  # USD per million input tokens (0 for own servers)
    price_out: float = 0.0
    monthly_budget_usd: float = 0.0  # 0 = none; when used up, fallbacks are tried
    keeps_data_local: bool = False  # runs on the company's servers: prompts stay
    skip_personal_data: bool = False  # prompts with personal data go to the fallbacks
    # With skip_personal_data and no backup route: "hide" the data and send, or "refuse".
    personal_data_no_backup: str = "hide"
    redact_pii: bool = False  # mask emails, phones and cards before sending
    enabled: bool = True
    # More addresses of the same model (cluster nodes), picked by endpoint_pool.py.
    extra_urls: list[str] | None = field(default_factory=list)
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    cache_minutes: int = 0  # Gateway Pro: cache identical requests this long (0 = off)
    block_prompt_attacks: bool = False  # refuse injection attempts (Soul Guard)
    attacks_by_meaning: bool = False  # also reworded ones, by meaning (slower)
    guard_when_down: str = "continue"  # Soul Guard down: "continue" unchecked, or "stop"
    # With attacks_by_meaning: a prompt not fully checked is "send"-ed, or the route "skip"-ped.
    unchecked_prompts: str = "send"
    blocked_reply: str = "error"  # blocked: "error" (403) or "reply" (rephrase note)
    meaning_strictness: str = "balanced"  # "lenient", "relaxed", "balanced" or "strict"
    max_prompt_tokens: int = 0  # newest message limit, about tokens; 0: none
    thinking: bool = False  # let the model think before it answers (gateway/thinking.py)
    # AI settings (temperature, max_tokens...; route_settings.py); missing: the model's own.
    settings: dict | None = field(default_factory=dict)
    # Not stored: whose provider key a call uses (Soul Cloud platform routes, set by platform_route).
    key_tenant_id: str | None = None

    @property
    def uses_guard(self) -> bool:
        """Whether calls ask Soul Guard first (gateway/guard.py)."""
        return self.redact_pii or self.skip_personal_data or self.block_prompt_attacks

    @property
    def urls(self) -> list[str]:
        return [self.base_url, *[u for u in self.extra_urls or [] if u != self.base_url]]

    @property
    def key_owner(self) -> str:
        return self.key_tenant_id or self.tenant_id

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        """USD for one call at this route's prices."""
        return (tokens_in * self.price_in + tokens_out * self.price_out) / 1_000_000


@dataclass
class GatewayKey:
    """A key an app uses to call the gateway. Only its hash is kept."""

    tenant_id: str
    name: str
    key_hash: str
    routes: list[str] = field(default_factory=list)  # allowed route names; empty = all
    monthly_budget_usd: float = 0.0  # 0 = no budget
    requests_per_minute: int = 0  # 0 = no limit
    local_only: bool = False  # only routes keeping data on company servers
    enabled: bool = True
    workflows: bool = False  # may run workflows published to all (/v1/workflows)
    owner_id: str | None = None  # its maker (pAIring user id); None for old keys
    owner_name: str | None = None  # their name, for the list
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class ModelUsage:
    tenant_id: str
    route: str
    key_id: str | None  # None for Soul's own calls
    input_tokens: int
    output_tokens: int
    cost_usd: float
    ok: bool
    workflow: str | None = None  # Soul's own calls: their workflow and run
    run_id: str | None = None
    user_id: str | None = None  # who it was for, when known
    id: str = field(default_factory=new_id)
    at: datetime = field(default_factory=utcnow)
    cached: bool = False  # from the route's cache: no cost


@dataclass
class WorkflowBudget:
    """What a workflow's AI steps may spend per calendar month (UTC) and per run. 0 = no limit."""

    tenant_id: str
    workflow_name: str
    monthly_usd: float = 0.0
    per_run_usd: float = 0.0
    local_only: bool = False  # only routes keeping data on company servers
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class ModelOffer:
    """A model on a platform key that organizations may use at a set price. is_default: new ones get a route."""

    connection_id: str  # platform provider key (default tenant)
    model: str  # the provider's own model name
    price_in: float = 0.0  # USD per million input tokens
    price_out: float = 0.0
    enabled: bool = True
    is_default: bool = False
    id: str = field(default_factory=new_id)
    created_at: datetime = field(default_factory=utcnow)
    price_cached: float = 0.0  # USD per million cached input tokens
    # The provider's price per million tokens (margin = price - cost). Never shown to organizations.
    cost_in: float = 0.0
    cost_out: float = 0.0
    cost_cached: float = 0.0
    route_name: str = ""  # route name in a new organization; "": the key's name
