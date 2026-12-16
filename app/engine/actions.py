"""Actions: what a step does ("slack.post_message", "http.request"). Mostly from connectors; the engine only knows
this interface."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.engine.flow_control import RateLimiter


class ActionError(Exception):
    """A step failed. retryable: worth another try (timeout, 429 or 5xx), not a bad request."""

    def __init__(self, message: str, retryable: bool = False, status: int | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status = status  # the service's HTTP status on errors


class ActionWaiting(Exception):
    """The step can't go on yet but isn't failing (e.g. an approval). The run waits, keeping its attempt."""

    def __init__(self, note: str, seconds: float = 3600) -> None:
        super().__init__(note)
        self.seconds = seconds


class SecretSource(Protocol):
    async def secret_for(
        self, tenant_id: str, connection_id: str, connector: str, reason: str, user_id: str | None = None
    ) -> dict: ...


@dataclass
class ActionContext:
    tenant_id: str
    run_id: str
    step_key: str
    connection_id: str | None
    secrets: SecretSource
    limiter: "RateLimiter | None" = None
    user_id: str | None = None  # the starter: "@me" connections and approvals
    workflow: str | None = None  # AI steps count cost to it (budgets.py)

    async def secret(self, connector: str) -> dict:
        if not self.connection_id:
            raise ActionError(f"Step {self.step_key!r} needs a {connector} connection")
        return await self.secrets.secret_for(
            self.tenant_id,
            self.connection_id,
            connector,
            reason=f"run {self.run_id} step {self.step_key}",
            user_id=self.user_id,
        )


class ToolBlocked(ActionError):
    """A tool refused for safety (a changed MCP tool): fails the step, not a tool error to work around."""


class Action(ABC):
    key: str
    title: str = ""

    @property
    def needs_connection(self) -> bool:
        return False

    @abstractmethod
    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]: ...


class ActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[str, Action] = {}

    def add(self, action: Action) -> None:
        self._actions[action.key] = action

    def get(self, key: str) -> Action:
        if key not in self._actions:
            raise ActionError(f"Unknown action {key!r}")
        return self._actions[key]

    def keys(self) -> list[str]:
        return sorted(self._actions)
