"""An Action for a non-HTTP connector (database, SFTP): checks params, gets the secret from the broker and keeps it
out of records. The host still goes through AddressGuard."""

import asyncio
import ssl
from abc import abstractmethod
from typing import Any

from app.connectors.address_guard import AddressGuard
from app.connectors.manifest import ActionSpec, ConnectorManifest
from app.engine.actions import Action, ActionContext, ActionError
from app.engine.flow_control import Rate

DEFAULT_PORTS = {"mysql": 3306, "postgresql": 5432, "sftp": 22, "imap": 993, "smtp": 587}
CONNECT_SECONDS = 15


class NativeAction(Action):
    def __init__(self, manifest: ConnectorManifest, name: str, spec: ActionSpec, guard: AddressGuard) -> None:
        self.manifest, self.spec, self.guard = manifest, spec, guard
        self.name = name
        self.key = f"{manifest.connector}.{name}"
        self.title = spec.title

    @property
    def needs_connection(self) -> bool:
        return True

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        params = self._checked(params)
        secret = await context.secret(self.manifest.connector)
        if context.limiter is not None:
            limit = self.manifest.rate_limit
            bucket = f"{self.manifest.connector}:{context.connection_id}"
            await context.limiter.acquire(
                context.tenant_id, bucket, Rate(limit.requests, limit.per_seconds) if limit else None
            )
        await self.guard.check(self.host(secret), self.port(secret))
        try:
            return await asyncio.wait_for(self.execute(secret, params), self.spec.timeout_seconds + CONNECT_SECONDS)
        except TimeoutError as error:
            raise ActionError(f"{self.key}: no answer in time", retryable=True) from error
        except ActionError:
            raise
        except ssl.SSLError as error:  # a certificate mismatch won't improve by retrying
            raise ActionError(f"{self.key}: the secure connection failed: {error}") from error
        except OSError as error:  # refused or unreachable: may be back soon
            raise ActionError(f"{self.key}: can't reach {self.host(secret)}: {error}", retryable=True) from error

    @staticmethod
    def host(secret: dict) -> str:
        return str(secret.get("host", "")).strip()

    def port(self, secret: dict) -> int:
        text = str(secret.get("port", "")).strip()
        return int(text) if text.isdigit() else DEFAULT_PORTS[self.manifest.driver]

    def _checked(self, params: dict[str, Any]) -> dict[str, Any]:
        merged = {name: spec.default for name, spec in self.spec.params.items()} | {
            k: v for k, v in params.items() if v is not None
        }
        missing = [n for n, spec in self.spec.params.items() if spec.required and merged.get(n) in (None, "")]
        if missing:
            raise ActionError(f"{self.key} needs: {', '.join(missing)}")
        try:
            for name, spec in self.spec.params.items():
                spec.check(name, merged.get(name))
        except ValueError as error:
            raise ActionError(f"{self.key}: {error}") from error
        return merged

    @abstractmethod
    async def execute(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]: ...


class BlockingAction(NativeAction):
    """For blocking libraries (imaplib, smtplib): runs in a thread with their socket timeouts."""

    async def execute(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(self.work, secret, params)

    @abstractmethod
    def work(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]: ...
