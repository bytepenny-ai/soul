"""Soul Guard for the AI gateway: on routes with checks the prompt goes to a Soul Guard server once per call. Servers
come from Soul Cloud (sealed) or SOUL_GUARD_SERVERS. When none answers, each route follows guard_when_down."""

import base64
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID
from app.services.kv_service import KvService
from app.vault.credential_vault import CredentialVault

logger = logging.getLogger("soul.gateway")
NAMESPACE = "_guard"
KEY = "servers"
TIMEOUT = 5.0
SKIP_SECONDS = 60  # a failed server is skipped this long
CACHE_SECONDS = 30


@dataclass(frozen=True)
class GuardServer:
    name: str
    url: str
    token: str


@dataclass(frozen=True)
class GuardAnswer:
    messages: list[dict[str, Any]]  # with personal data masked
    personal: bool  # personal data was found
    attack: str | None  # the phrase that looks like an injection attempt
    attack_by: str | None = None  # "pattern" or "meaning"
    unchecked: str | None = None  # why the meaning check read only part (nothing found)
    levels: tuple[str, ...] = ()  # strictness levels where the meaning score counts


class GuardServerList:
    """Where the servers are kept: sealed in the platform store, or SOUL_GUARD_SERVERS."""

    def __init__(self, kv: KvService, vault: CredentialVault) -> None:
        self.kv = kv
        self.vault = vault
        self._cache: tuple[float, list[GuardServer]] | None = None

    @staticmethod
    def from_env() -> list[GuardServer] | None:
        raw = os.environ.get("SOUL_GUARD_SERVERS", "").strip()
        if not raw:
            return None
        return [GuardServer(s["name"], s["url"].rstrip("/"), s["token"]) for s in json.loads(raw)]

    async def all(self) -> list[GuardServer]:
        if self._cache and time.monotonic() - self._cache[0] < CACHE_SECONDS:
            return self._cache[1]
        found = self.from_env()
        if found is None:
            try:
                found = await self._stored()
            except Exception as error:  # sealed vault or bad data: each route's when-down applies
                logger.warning("Soul Guard servers can't be read: %s", error)
                found = []
        self._cache = (time.monotonic(), found)
        return found

    async def _stored(self) -> list[GuardServer]:
        stored = await self.kv.get(DEFAULT_TENANT_ID, NAMESPACE, KEY, system=True)
        if not isinstance(stored, str):
            return []
        opened = await self.vault.open_data(DEFAULT_TENANT_ID, f"{NAMESPACE}/{KEY}", base64.b64decode(stored))
        return [GuardServer(s["name"], s["url"], s["token"]) for s in json.loads(opened)]

    async def save(self, servers: list[GuardServer]) -> None:
        data = json.dumps([{"name": s.name, "url": s.url.rstrip("/"), "token": s.token} for s in servers]).encode()
        sealed = await self.vault.seal_data(DEFAULT_TENANT_ID, f"{NAMESPACE}/{KEY}", data)
        await self.kv.put(DEFAULT_TENANT_ID, NAMESPACE, KEY, base64.b64encode(sealed).decode(), system=True)
        self._cache = None


class RouteGuard:
    def __init__(self, servers: GuardServerList, http: httpx.AsyncClient) -> None:
        self.servers = servers
        self.http = http
        self._down_until: dict[str, float] = {}

    def forget(self) -> None:
        """A new server list: every server is tried again."""
        self._down_until.clear()

    async def check(self, tenant_id: str, messages: list[dict[str, Any]], meaning: bool = False) -> GuardAnswer | None:
        """Every check at once; None when no server answers. meaning: also check by meaning."""
        body = {
            "messages": messages,
            "checks": {
                "personal_data": {"action": "mask"},
                "prompt_attacks": {"action": "find", "meaning": meaning, "strictness": "strict"},
            },
            "origin": {"source": "route", "tenant": tenant_id},
        }
        now = time.monotonic()
        for server in await self.servers.all():
            if self._down_until.get(server.url, 0) > now:
                continue
            try:
                answer = await self.http.post(f"{server.url}/api/check", json=body, timeout=TIMEOUT,
                                              headers={"Authorization": f"Bearer {server.token}"})  # fmt: skip
                answer.raise_for_status()
                found = answer.json()
                return GuardAnswer(found["messages"], bool(found.get("personal_data")), found.get("attack"),
                                   found.get("attack_by") or ("pattern" if found.get("attack") else None),
                                   found.get("unchecked"), tuple(found.get("meaning_levels") or ()))  # fmt: skip
            except (httpx.HTTPError, ValueError, KeyError) as error:
                self._down_until[server.url] = now + SKIP_SECONDS
                logger.warning("Soul Guard %s didn't answer: %s", server.name, error)
        return None


class GuardCall:
    """One gateway call's guard answer, asked once, only when a route needs it."""

    def __init__(self, guard: "RouteGuard | None", tenant_id: str, messages: list[dict[str, Any]]) -> None:
        self.guard = guard
        self.tenant_id = tenant_id
        self.messages = messages
        self.asked = False
        self.answer: GuardAnswer | None = None
        self.meaning = False  # set by the route picker: a route checks by meaning

    async def get(self) -> GuardAnswer | None:
        if not self.asked:
            self.asked = True
            if self.guard is not None:
                self.answer = await self.guard.check(self.tenant_id, self.messages, self.meaning)
        return self.answer

    def attack(self, routes: list[ModelRoute]) -> str | None:
        """The injection phrase, when a route that may answer blocks it (at its own strictness)."""
        if self.answer is None or self.answer.attack is None:
            return None
        by_meaning = self.answer.attack_by == "meaning"
        levels = self.answer.levels
        blocks = any(r.block_prompt_attacks and (not by_meaning or (r.attacks_by_meaning and r.meaning_strictness
                                                                     in levels)) for r in routes)  # fmt: skip
        return self.answer.attack if blocks else None

    def outgoing(self, route: ModelRoute, body: dict) -> dict:
        """The body a route gets: masked when it masks personal data and the guard answered."""
        if route.redact_pii and self.answer is not None:
            return {**body, "messages": self.answer.messages}
        return body
