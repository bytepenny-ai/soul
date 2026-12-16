"""Connectors under load: workflow addresses can't reach this server or cloud metadata, oversized answers fail the
step, broken connector files are skipped, and the session-token cache doesn't only grow."""

import asyncio
import ipaddress
import time

import httpx
import pytest

from app.connectors.address_guard import AddressGuard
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
