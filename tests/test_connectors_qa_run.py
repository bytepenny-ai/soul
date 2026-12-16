"""QA of every connector action against a pretend service (no real calls): requests must be sound and secrets stay
where they belong; answers come from the action's output template, so broken output paths or list shapes show."""

import json
import re
from typing import Any

import httpx
import pytest

from app.connectors.catalog import ConnectorCatalog
from app.connectors.http_action import HttpAction
from app.connectors.session_tokens import SESSION_TOKENS
from app.engine.actions import ActionContext
from app.services.connection_test import TypedSecret

CATALOG = ConnectorCatalog(httpx.AsyncClient()).load()
SKIPPED = {"http", "ical", "ai_provider", "aws", "rss", "web"}  # these read XML, feeds or pages
CASES = [
    (m.connector, name)
    for m in CATALOG.manifests.values()
    for name, spec in [*m.actions.items(), *([("test", m.test)] if m.test else [])]
    if m.connector not in SKIPPED and m.driver == "http" and spec.read_as == "json"  # native drivers: own tests
]
ID_IN_ADDRESS = {"twilio", "plivo"}  # the account ID is part of every address
BODY_PATH = re.compile(r"response\.body((?:\.[A-Za-z0-9_\-]+)*)")
SAMPLES = {"string": "abc", "integer": 7, "number": 1.5, "boolean": True, "object": {"k": "v"}, "array": ["a"]}
PATTERN_SAMPLES = (
    "ABC", "123", "https://example.test", "https://example.test/feed", "0123456789abcdef" * 2, "i-0abc1234def",
    "appABCDEFGHIJ1234", "recABCDEFGHIJ1234", "2026-11-01", "0123456789", "01234567-89ab-cdef-0123-456789abcdef",
    "d-" + "0123456789abcdef" * 2, "example.com", "power_on", "poweron", "boot", "start", "text/plain",
    "subscribed", "HTML", "0123456789abcdef01234567", "0123456789abcdefghij012345", "972501234567", "comment",
    "user", "pending", "active", "t3_abc123", "accounts/pub-123", "act_123", "urn:li:organization:1",
    "https://api.calendly.com/users/ABC", "0x" + "0123456789abcdef" * 2 + "01234567", "20261101", "pay_abc123",
    "BTC-USD", "AB123456", "0123456789abcdef" * 2 + "01234567", "trk_" + "0123456789abcdef" * 2, "ws-ABCDEFGHIJ12",
    "32.08,34.78", "v2/accounting/od/rates_of_exchange",
)  # fmt: skip


def sample(spec) -> Any:
    if spec.default is not None:
        return spec.default
    if spec.pattern:
        return next((v for v in PATTERN_SAMPLES if re.fullmatch(spec.pattern, v)), "ABC")
    return SAMPLES[spec.type]


def shaped(output: Any, as_list: bool, fields: dict, extra: Any = None) -> Any:
    """A body the output template can read: every named path exists; lists hold one item."""
    root: dict = {}
    paths = BODY_PATH.findall(json.dumps([output, extra], default=str))
    leaf: Any = [{k: "v" for k in fields}] if as_list else "v"
    whole: Any = None
    for path in paths:
        parts = [p for p in path.split(".") if p]
        if parts and parts[0].isdigit():  # the answer is a list: [meta, items] or [item]
            rows = [{} for _ in range(int(parts[0]) + 1)]
            if len(parts) > 1:
                rows[int(parts[0])][parts[1]] = "v"
            else:
                rows[int(parts[0])] = leaf
            return rows
        if not parts:
            whole = leaf if as_list else {"x": "v"}
            continue
        node: Any = root
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            if part.isdigit():  # a list position: lists hold one item
                continue
            nxt_is_index = not last and parts[i + 1].isdigit()
            if last:
                node.setdefault(part, leaf)
            else:
                node = node.setdefault(part, [{}] if nxt_is_index else {})
                if nxt_is_index:
                    node = node[0]
    return whole if whole is not None and not root else (root or {"ok": True})


def secrets_for(manifest) -> dict:
    values = {f: f"s3cret-{f}".lower() for f in manifest.auth.secret_fields}
    if manifest.auth.type == "oauth2":
        values["access_token"] = "s3cret-access"
    if manifest.auth.type == "session":
        values["session_token"] = "s3cret-session"
    for name in manifest.auth.extra_fields:
        values[name] = manifest.auth.choices.get(name, [f"x{name.lower().replace('_', '-')}"])[0]
        if name == "host" or name.endswith("host"):
            values[name] = "svc.example.test"
    return values


@pytest.mark.parametrize("connector, name", CASES, ids=[f"{c}.{n}" for c, n in CASES])
async def test_the_action_runs_cleanly_and_keeps_its_secrets_where_they_belong(connector, name):
    manifest = CATALOG.manifests[connector]
    spec = manifest.test if name == "test" else manifest.actions[name]
    seen: list[httpx.Request] = []
    body = shaped(spec.output, spec.returns == "list", spec.item_fields, spec.ok_when)

    login = None
    if manifest.auth.type == "session":
        login = shaped(manifest.auth.session.token, False, {})
        login = login if isinstance(login, dict) else {"access_token": "tok"}

    first = [True]

    def pretend(request: httpx.Request) -> httpx.Response:
        if login is not None and first[0]:
            first[0] = False
            return httpx.Response(200, json=login)  # a session login's sign-in comes first
        seen.append(request)
        return httpx.Response(200, json=body)

    secret = secrets_for(manifest)
    if login is not None:
        SESSION_TOKENS.forget(manifest, secret)  # no sign-in kept from another test
    if manifest.auth.type == "session" and "access_token" in manifest.auth.session.token:
        secret["session_token"] = "s3cret-session"
    client = httpx.AsyncClient(transport=httpx.MockTransport(pretend))
    action = HttpAction(manifest, name, spec, client)
    params = {k: sample(p) for k, p in spec.params.items()}
    context = ActionContext("t", "qa", "step", "conn", TypedSecret(secret))
    result = await action.run(context, params)
    request = seen[-1]
    assert request.url.scheme == "https" and request.url.host not in {"localhost", "127.0.0.1"}, str(request.url)
    assert "{{" not in str(request.url) and "None" not in request.url.path, str(request.url)
    if request.content:
        assert "s3cret" not in request.content.decode(errors="ignore"), "a secret was sent in the body"
        if request.headers.get("content-type", "").startswith("application/json"):
            json.loads(request.content)
    in_url = manifest.auth.query_param or manifest.auth.in_url or manifest.auth.query_fields
    if not in_url and manifest.auth.type != "none" and connector not in ID_IN_ADDRESS:
        assert "s3cret" not in str(request.url), f"a secret is in the address: {request.url}"
    if manifest.auth.type in {"bearer", "oauth2", "basic", "session"} or (
        manifest.auth.type == "api_key" and not in_url
    ):
        assert (
            request.headers.get("authorization")
            or request.headers.get((manifest.auth.header or "").lower() or "x")
            or (manifest.auth.type == "session" and manifest.auth.session.header.lower() in request.headers)
        )
    if spec.returns == "list" and "value" in result:
        assert isinstance(result["value"], list), f"{connector}.{name} should give a list"
