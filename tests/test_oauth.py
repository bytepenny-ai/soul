"""oauth.py: PKCE sign-in, sealed tokens, refresh only when needed and only once."""

import asyncio
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.connectors.catalog import BUILT_IN, ConnectorCatalog
from app.domain.records import DEFAULT_TENANT_ID as T
from app.engine.actions import ActionContext, ActionError, ActionRegistry
from app.vault.broker import CredentialBroker
from app.vault.oauth import OAuthError, OAuthFlow

CLIENT = {"client_id": "app-1", "client_secret": "shh"}
CALLBACK = "https://pairing.test/soul/oauth/callback"


class FakeProvider:
    def __init__(self) -> None:
        self.token_calls: list[dict] = []
        self.api_calls: list[httpx.Request] = []
        self.expires_in = 3600

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_calls.append(form)
            if form.get("code") == "bad":
                return httpx.Response(400, json={"error": "invalid_grant"})
            n = len(self.token_calls)
            return httpx.Response(
                200, json={"access_token": f"at-{n}", "refresh_token": f"rt-{n}", "expires_in": self.expires_in}
            )
        self.api_calls.append(request)
        return httpx.Response(200, json={"me": "dana"})


@pytest.fixture
async def acme(storage, vault):
    provider = FakeProvider()
    http = httpx.AsyncClient(transport=httpx.MockTransport(provider.handle))
    catalog = ConnectorCatalog(http, [BUILT_IN, Path(__file__).parent / "connectors"]).load()
    flow = OAuthFlow(catalog, storage, vault, http)
    yield flow, provider, catalog
    await http.aclose()


async def _connect(flow: OAuthFlow):
    connection, url = await flow.start(T, "acme", "Acme team", CLIENT, CALLBACK, actor="dana")
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert connection.status == "pending" and query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == CALLBACK and query["scope"] == "read write" and query["access_type"] == "offline"
    return connection, query["state"]


async def test_sign_in_stores_sealed_tokens_and_actions_use_them(acme, storage):
    flow, provider, catalog = acme
    connection, state = await _connect(flow)
    with pytest.raises(OAuthError):
        await flow.finish(T, state.split(".")[0] + ".forged", "code-1", actor="dana")
    connection = await flow.finish(T, state, "code-1", actor="dana")
    assert connection.status == "active" and b"at-1" not in connection.secret
    assert provider.token_calls[0]["code_verifier"] and provider.token_calls[0]["grant_type"] == "authorization_code"
    with pytest.raises(OAuthError):
        await flow.finish(T, state, "code-1", actor="dana")  # a state works once

    broker = CredentialBroker(flow.vault, storage.connections, flow)
    registry = ActionRegistry()
    catalog.register(registry)
    context = ActionContext(T, "run1", "me", connection.id, broker)
    assert await registry.get("acme.me").run(context, {}) == {"status": 200, "body": {"me": "dana"}}
    assert provider.api_calls[-1].headers["Authorization"] == "Bearer at-1"


async def test_an_expiring_token_is_refreshed_once(acme, storage):
    flow, provider, _ = acme
    provider.expires_in = 30  # inside the margin: every use would refresh
    connection, state = await _connect(flow)
    connection = await flow.finish(T, state, "code-1", actor="dana")
    provider.expires_in = 3600
    secrets = await asyncio.gather(*(flow.fresh_secret(connection, "test") for _ in range(5)))
    assert {s["access_token"] for s in secrets} == {"at-2"}
    assert [c["grant_type"] for c in provider.token_calls] == ["authorization_code", "refresh_token"]
    stored = await storage.connections.get(T, connection.id)
    assert (await flow.fresh_secret(stored, "test"))["access_token"] == "at-2" and len(provider.token_calls) == 2


async def test_a_refused_refresh_marks_the_connection_for_signing_in_again(acme, storage):
    flow, provider, _ = acme
    provider.expires_in = 30
    connection, state = await _connect(flow)
    connection = await flow.finish(T, state, "code-1", actor="dana")

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    flow.http._transport = httpx.MockTransport(refuse)
    with pytest.raises(ActionError, match="sign in again"):
        await flow.fresh_secret(connection, "test")
    assert (await storage.connections.get(T, connection.id)).status == "reconnect"


async def test_a_pasted_client_id_loses_its_spaces(acme):
    """Pasted with a space or line break, Google answers "OAuth client was not found"."""
    flow, _, _ = acme
    pasted = {"client_id": "  app-1\n", "client_secret": " shh "}
    _, url = await flow.start(T, "acme", "Acme team", pasted, CALLBACK, actor="dana")
    assert parse_qs(urlsplit(url).query)["client_id"] == ["app-1"]
