"""Connectors under load: workflow addresses can't reach this server or cloud metadata, oversized answers fail the
step, broken connector files are skipped, and the session-token cache doesn't only grow."""

import asyncio
import ipaddress
import time

import httpx
import pytest

from app.connectors.address_guard import TENANT_ADDRESS, AddressGuard, AddressRefused
from app.connectors.catalog import BUILT_IN, ConnectorCatalog
from app.connectors.http_action import HttpAction
from app.connectors.session_tokens import SessionTokens
from app.engine.actions import ActionError


@pytest.mark.parametrize(
    ("address", "default", "blocking"),
    [
        ("127.0.0.1", False, False),  # this server (Soul's own API)
        ("::1", False, False),
        ("169.254.169.254", False, False),  # the cloud's metadata service
        ("10.0.0.5", True, False),  # private network: on-premises yes, hosted no
        ("192.168.1.20", True, False),
        ("93.184.216.34", True, True),  # the internet
    ],
)
def test_which_addresses_are_refused(address, default, blocking):
    ip = ipaddress.ip_address(address)
    assert (AddressGuard().refused(ip) == "") is default
    assert (AddressGuard(block_private=True).refused(ip) == "") is blocking


async def test_a_name_is_resolved_before_it_is_checked():
    with pytest.raises(ActionError, match="this server itself"):
        await AddressGuard().check("localhost", 8430)


def _action(connector: str, name: str, handler, **spec_changes) -> HttpAction:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    manifest = ConnectorCatalog(client).load().manifests[connector]
    spec = manifest.actions[name].model_copy(update=spec_changes)
    return HttpAction(manifest, name, spec, client)


async def test_a_workflow_address_to_this_server_is_refused_but_admin_set_ones_are_not():
    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    chosen = _action("http", "request", ok)
    with pytest.raises(ActionError, match="isn't allowed"):
        await chosen._send(chosen._checked({"url": "http://127.0.0.1:8430/api/runs"}), {})
    assert not _action("cloudflare", "list_zones", ok).chosen_address  # address from the connector


async def test_an_oversized_answer_fails_the_step():
    def big(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (2 * 1024 * 1024))

    action = _action("http", "request", big, max_response_mb=1)
    with pytest.raises(ActionError, match="bigger than 1 MB"):
        await action._send(action._checked({"url": "https://example.org/big"}), {})


def test_a_broken_connector_file_is_skipped_not_fatal(tmp_path):
    (tmp_path / "broken.yaml").write_text("connector: broken\ntitle: [not, closed\n")
    fine = "connector: fine\ntitle: Fine\ndescription: ok\nbase_url: https://x.test\n"
    fine += "actions:\n  get: {title: Get, url: /}\n"
    (tmp_path / "fine.yaml").write_text(fine)
    catalog = ConnectorCatalog(httpx.AsyncClient(), [tmp_path]).load()
    assert "fine" in catalog.manifests and len(catalog.problems) == 1 and catalog.problems[0].startswith("broken.yaml")
    assert ConnectorCatalog(httpx.AsyncClient(), [BUILT_IN]).load().problems == []  # ours all load


def test_expired_session_tokens_and_idle_locks_are_dropped():
    tokens = SessionTokens()
    tokens._tokens = {"old": ("t", time.monotonic() - 1), "live": ("t", time.monotonic() + 600)}
    tokens._locks = {"old": asyncio.Lock(), "live": asyncio.Lock(), "gone": asyncio.Lock()}
    tokens._prune(keep="live")
    assert set(tokens._tokens) == {"live"} and set(tokens._locks) == {"live"}


def _hooked(guard: AddressGuard) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []})),
        event_hooks={"request": [guard.on_request]},
    )


@pytest.mark.parametrize(
    ("url", "cloud", "self_hosted"),
    [
        ("http://169.254.169.254/latest/meta-data/", False, False),  # the cloud's metadata service, always refused
        ("http://127.0.0.1:8431/api/health", False, True),  # a local model is fine only when self-hosted
        ("http://172.31.41.80:3306/", False, True),
        ("http://93.184.216.34/v1/models", True, True),
    ],
)
async def test_tenant_set_provider_and_mcp_addresses_are_checked(url, cloud, self_hosted):
    for guard, allowed in ((AddressGuard(block_private=True), cloud), (AddressGuard(allow_loopback=True), self_hosted)):
        async with _hooked(guard) as client:
            if allowed:
                assert (await client.get(url, extensions=TENANT_ADDRESS)).status_code == 200
            else:
                with pytest.raises(AddressRefused):
                    await client.get(url, extensions=TENANT_ADDRESS)


async def test_unmarked_requests_skip_the_tenant_check():
    async with _hooked(AddressGuard(block_private=True)) as client:
        assert (await client.get("http://127.0.0.1:8440/health")).status_code == 200  # admin-set, e.g. Soul Guard


async def test_a_provider_key_cannot_list_models_from_the_metadata_service():
    from app.gateway.providers import OpenAICompatible, ProviderError

    async with _hooked(AddressGuard(block_private=True)) as client:
        with pytest.raises(ProviderError, match="metadata"):
            await OpenAICompatible(client).models("http://169.254.169.254/latest", {"api_key": "x"})


async def test_an_mcp_server_on_this_server_is_refused_in_the_cloud():
    from app.mcp_gateway.client import McpClient, McpError

    async with _hooked(AddressGuard(block_private=True)) as client:
        with pytest.raises(McpError, match="this server itself"):
            await McpClient(client, "http://127.0.0.1:8431/mcp").list_tools()
