"""OAuth2 connections: authorization code with PKCE, one refresh at a time.

1. start: saves a sealed pending connection (state, PKCE verifier) and returns the sign-in URL.
2. finish: pAIring passes back code and state; the code becomes tokens.
3. fresh_secret refreshes near expiry under a row lock, since some providers revoke the old refresh token.
"""

import asyncio
import base64
import hashlib
import hmac
import secrets
import time
from urllib.parse import urlencode

import httpx

from app.connectors.catalog import ConnectorCatalog
from app.connectors.manifest import AuthSpec
from app.domain.ids import utcnow
from app.domain.records import AuditEvent, Connection
from app.engine.actions import ActionError
from app.storage.ports import Storage
from app.vault.credential_vault import CredentialVault

PENDING_SECONDS = 15 * 60
REFRESH_MARGIN_SECONDS = 120


class OAuthError(Exception):
    pass


class OAuthFlow:
    def __init__(self, catalog: ConnectorCatalog, storage: Storage, vault: CredentialVault, http: httpx.AsyncClient):
        self.catalog = catalog
        self.storage = storage
        self.vault = vault
        self.http = http
        self._locks: dict[str, asyncio.Lock] = {}  # this process; the row lock covers others

    async def start(
        self,
        tenant_id: str,
        connector: str,
        name: str,
        client: dict,
        redirect_uri: str,
        actor: str,
        owner_id: str | None = None,
    ):
        """Returns (pending connection, sign-in URL). A personal connection (owner_id) uses the company's OAuth app
        (from the admins' connection) when no client is given."""
        auth = self._auth(connector)
        # pasted values often carry spaces or line breaks (Google then finds no client)
        client = {k: v.strip() if isinstance(v, str) else v for k, v in client.items()}
        if owner_id and not client.get("client_id"):
            client = {**client, **await self._company_app(tenant_id, connector)}
        if not client.get("client_id") or not client.get("client_secret"):
            raise OAuthError("Give the app's client_id and client_secret")
        missing = [f for f in auth.extra_fields if not client.get(f)]
        if missing:
            raise OAuthError(f"Also needed: {', '.join(missing)}")
        try:
            auth.check_settings(client)
        except ValueError as error:
            raise OAuthError(str(error)) from error
        nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        connection = Connection(tenant_id, connector, name, secret=b"", status="pending", owner_id=owner_id)
        pending = {
            **{f: client[f] for f in auth.extra_fields},
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "redirect_uri": redirect_uri,
            "nonce_hash": hashlib.sha256(nonce.encode()).hexdigest(),
            "verifier": verifier,
            "pending_until": time.time() + PENDING_SECONDS,
        }
        connection.secret = await self.vault.seal_secret(tenant_id, connection.id, pending)
        await self.storage.connections.save(connection)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": redirect_uri,
            "scope": auth.scope_separator.join(auth.scopes),
            "state": f"{connection.id}.{nonce}",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **auth.authorize_params,
        }
        await self._log(tenant_id, actor, "connection.oauth_start", connection.id, connector)
        return connection, f"{auth.endpoint(auth.authorize_url, client)}?{urlencode(query)}"

    async def finish(
        self, tenant_id: str, state: str, code: str, actor: str, user_id: str | None = None, builds: bool = True
    ) -> Connection:
        """user_id and builds: who finishes. Personal sign-ins by their owner, company ones by an admin or builder."""
        connection_id, _, nonce = state.partition(".")
        connection = await self.storage.connections.get(tenant_id, connection_id)
        if connection is None or connection.status != "pending":
            raise OAuthError("This sign-in isn't waiting any more; start again")
        mine = connection.owner_id is not None and connection.owner_id == user_id
        company_by_builder = connection.owner_id is None and builds
        if not (mine or company_by_builder):
            raise OAuthError("This sign-in was started by someone else")
        pending = await self.vault.open_secret(tenant_id, connection.id, connection.secret, actor, "oauth finish")
        if not hmac.compare_digest(hashlib.sha256(nonce.encode()).hexdigest(), pending["nonce_hash"]):
            raise OAuthError("The sign-in's state doesn't match")
        if time.time() > pending["pending_until"]:
            raise OAuthError("The sign-in took too long; start again")
        auth = self._auth(connection.connector)
        tokens = await self._token_call(
            auth,
            pending,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": pending["redirect_uri"],
                "code_verifier": pending["verifier"],
            },
        )
        kept = ["client_id", "client_secret", *auth.extra_fields]
        secret = {**{k: pending[k] for k in kept}, **tokens}
        connection.secret = await self.vault.seal_secret(tenant_id, connection.id, secret)
        connection.status, connection.updated_at = "active", utcnow()
        await self.storage.connections.save(connection)
        await self._log(tenant_id, actor, "connection.oauth_finish", connection.id, connection.connector)
        return connection

    async def fresh_secret(self, connection: Connection, reason: str) -> dict:
        """The tokens, refreshed first when they expire within REFRESH_MARGIN_SECONDS."""
        if connection.status != "active":
            raise ActionError(f"Connection {connection.name!r} needs signing in again (Soul > Connectors)")
        secret = await self._open(connection, reason)
        if not self._expiring(secret):
            return secret
        result: dict = {}

        async def refresh(locked: Connection) -> Connection | None:
            current = await self._open(locked, "oauth refresh")
            if not self._expiring(current):  # refreshed by another worker meanwhile
                result.update(current)
                return None
            if not current.get("refresh_token"):
                raise ActionError(f"Connection {locked.name!r} expired and can't be refreshed; sign in again")
            auth = self._auth(locked.connector)
            try:
                tokens = await self._token_call(
                    auth, current, {"grant_type": "refresh_token", "refresh_token": current["refresh_token"]}
                )
            except OAuthError as error:
                locked.status = "reconnect"
                result["error"] = str(error)
                return locked
            current.update({k: v for k, v in tokens.items() if v is not None})
            locked.secret = await self.vault.seal_secret(locked.tenant_id, locked.id, current)
            locked.updated_at = utcnow()
            result.update(current)
            return locked

        async with self._locks.setdefault(connection.id, asyncio.Lock()):
            await self.storage.connections.update_locked(connection.tenant_id, connection.id, refresh)
        if "error" in result:
            raise ActionError(f"Refreshing {connection.name!r} failed ({result['error']}); sign in again")
        return result

    async def _token_call(self, auth: AuthSpec, client: dict, form: dict) -> dict:
        headers = {"Accept": "application/json"}
        if auth.client_auth == "basic":
            pair = f"{client['client_id']}:{client['client_secret']}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        else:
            form = {**form, "client_id": client["client_id"], "client_secret": client["client_secret"]}
        try:
            response = await self.http.post(
                auth.endpoint(auth.token_url, client), data=form, headers=headers, timeout=30
            )
            body = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise OAuthError(f"The token call failed: {error}") from error
        if response.status_code >= 400 or "access_token" not in body:
            raise OAuthError(str(body.get("error_description") or body.get("error") or response.status_code))
        expires_in = body.get("expires_in")
        return {
            "access_token": body["access_token"],
            "refresh_token": body.get("refresh_token"),
            "expires_at": time.time() + float(expires_in) if expires_in else None,
        }

    async def _company_app(self, tenant_id: str, connector: str) -> dict:
        company = [
            c for c in await self.storage.connections.list(tenant_id) if c.connector == connector and c.owner_id is None
        ]
        if not company:
            raise OAuthError(f"An admin has to connect {connector} for the company first (Soul > Connectors)")
        secret = await self._open(company[0], "oauth app for a personal connection")
        return {"client_id": secret["client_id"], "client_secret": secret["client_secret"]}

    async def _open(self, connection: Connection, reason: str) -> dict:
        return await self.vault.open_secret(connection.tenant_id, connection.id, connection.secret, "broker", reason)

    @staticmethod
    def _expiring(secret: dict) -> bool:
        expires_at = secret.get("expires_at")
        return bool(expires_at) and expires_at - time.time() < REFRESH_MARGIN_SECONDS

    def _auth(self, connector: str) -> AuthSpec:
        manifest = self.catalog.get(connector)
        if manifest is None or manifest.auth.type != "oauth2":
            raise OAuthError(f"{connector!r} doesn't sign in with OAuth")
        return manifest.auth

    async def _log(self, tenant_id: str, actor: str, action: str, target: str, connector: str) -> None:
        await self.storage.audit.append(
            AuditEvent(tenant_id, actor, action, target=target, detail={"connector": connector})
        )
