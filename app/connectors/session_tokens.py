"""Session tokens for connectors whose login is traded for a short-lived token (auth type session, like WizCloud).
In memory only: a restart signs in again. One sign-in at a time per login."""

import asyncio
import hashlib
import json
import time
from typing import Any

import httpx

from app.connectors.manifest import ConnectorManifest
from app.engine.actions import ActionError
from app.templating import Template, TemplateError


class SessionTokens:
    def __init__(self) -> None:
        self._tokens: dict[str, tuple[str, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def key(manifest: ConnectorManifest, secret: dict) -> str:
        """Per connector and login: a changed login gets a new session."""
        digest = hashlib.sha256(json.dumps(secret, sort_keys=True, default=str).encode()).hexdigest()
        return f"{manifest.connector}:{digest}"

    async def token(self, manifest: ConnectorManifest, secret: dict, client: httpx.AsyncClient) -> str:
        key = self.key(manifest, secret)
        async with self._locks.setdefault(key, asyncio.Lock()):
            cached = self._tokens.get(key)
            if cached and cached[1] > time.monotonic():
                return cached[0]
            token = await self._sign_in(manifest, secret, client)
            self._tokens[key] = (token, time.monotonic() + manifest.auth.session.ttl_seconds)
            self._prune(keep=key)
            return token

    def _prune(self, keep: str) -> None:
        """Drops expired tokens and unused locks so the cache doesn't only grow. Runs on sign-in."""
        now = time.monotonic()
        for key in [k for k, (_, until) in self._tokens.items() if until <= now and k != keep]:
            del self._tokens[key]
        for key in [k for k, lock in self._locks.items() if k not in self._tokens and not lock.locked() and k != keep]:
            del self._locks[key]

    def forget(self, manifest: ConnectorManifest, secret: dict) -> None:
        """After the service refused the token (expired early or revoked)."""
        self._tokens.pop(self.key(manifest, secret), None)

    @staticmethod
    async def _sign_in(manifest: ConnectorManifest, secret: dict, client: httpx.AsyncClient) -> str:
        spec = manifest.auth.session
        scope = {"secret": secret, "env": manifest.env(secret)}
        url = Template.render(spec.url, scope)
        if not url.startswith(("http://", "https://")):
            url = Template.render(manifest.base_url, scope).rstrip("/") + "/" + url.lstrip("/")
        body = Template.render(spec.body, scope) if spec.body is not None else None
        form = Template.render(spec.form, scope) if spec.form is not None else None
        auth = (str(secret.get(spec.basic[0], "")), str(secret.get(spec.basic[1], ""))) if spec.basic else None
        try:
            response = await client.request(spec.method, url, json=body, data=form, auth=auth, timeout=30)
        except httpx.HTTPError as error:
            raise ActionError(f"{manifest.title}: signing in failed: {error}", retryable=True) from error
        if response.status_code >= 400:
            raise ActionError(f"{manifest.title}: the login was refused (HTTP {response.status_code})")
        answer: Any
        try:
            answer = response.json()
        except ValueError:
            answer = response.text.strip().strip('"')
        try:
            token = Template.render(spec.token, {"response": {"status": response.status_code, "body": answer}})
        except TemplateError:
            token = answer if isinstance(answer, str) else None
        if not isinstance(token, str) or not token.strip():
            raise ActionError(f"{manifest.title}: signing in gave no session token")
        return token.strip()


SESSION_TOKENS = SessionTokens()
