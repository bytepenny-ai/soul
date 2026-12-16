"""QA of the whole catalog without calls: each connector's YAML is checked for mistakes the request tests miss
(a secret the login lacks, an unused param, a path a param could change)."""

import json
import re
from pathlib import Path

import httpx
import pytest

from app.connectors.catalog import BUILT_IN, ConnectorCatalog
from app.connectors.manifest import ConnectorManifest

CATALOG = ConnectorCatalog(httpx.AsyncClient()).load()
MANIFESTS = [m for m in CATALOG.manifests.values()]
IDS = [m.connector for m in MANIFESTS]
RESTRICTED_NAMES = re.compile(
    r"\b(Iran|Syria|Lebanon|Iraq|Cuba|North Korea|Russia|Belarus|Afghanistan|Pakistan|Qatar|Yemen|Tunisia|Sudan"
    r"|Saudi|Palestin\w*|Malaysia|Libya|Kuwait|Turkey|Turkiye)\b",
    re.I,
)
SECRET_REF = re.compile(r"secret\.([A-Za-z0-9_]+)")
PARAM_REF = re.compile(r"params\.([A-Za-z0-9_]+)")
PATH_PARAM = re.compile(r"\{\{\s*params\.([A-Za-z0-9_]+)\s*\}\}")


def _actions(m: ConnectorManifest):
    yield from m.actions.items()
    if m.test:
        yield "test", m.test


def _dump(value) -> str:
    if value is None or isinstance(value, (dict, list, str)):
        return json.dumps(value, default=str)
    return json.dumps(value.model_dump(), default=str)


def test_the_catalog_is_big_and_every_id_is_unique():
    assert len(MANIFESTS) >= 300 and len(set(IDS)) == len(IDS)
    assert len({m.title.lower() for m in MANIFESTS}) == len(MANIFESTS), "two connectors share a title"


@pytest.mark.parametrize("m", MANIFESTS, ids=IDS)
def test_templates_use_only_secrets_the_login_has(m):
    """The request tests give a big sample login; a real one holds only its own fields."""
    allowed = set(m.auth.secret_fields) | {"session_token", "environment"}
    used = set(SECRET_REF.findall(_dump(m.model_dump(exclude={"help"}))))
    assert used <= allowed, f"{m.connector} uses secret.{sorted(used - allowed)} but its login has {sorted(allowed)}"


@pytest.mark.parametrize("m", MANIFESTS, ids=IDS)
def test_secrets_never_go_in_a_body(m):
    for name, spec in _actions(m):
        assert "secret." not in _dump(spec.body), f"{m.connector}.{name}: a secret in the body"


@pytest.mark.parametrize("m", MANIFESTS, ids=IDS)
def test_every_param_is_used_and_every_used_param_exists(m):
    if m.driver != "http":  # native drivers read params in code (test_native_connectors.py)
        return
    for name, spec in _actions(m):
        text = _dump({k: v for k, v in spec.model_dump().items() if k not in ("params", "item_fields", "title")})
        used = set(PARAM_REF.findall(text)) | ({spec.keep_param} if spec.keep_param else set())
        if spec.read_as in ("ical", "ical_gaps", "feed", "page"):  # the reader takes from, to, limit itself
            used = declared = set(spec.params)
            continue
        declared = set(spec.params)
        assert used <= declared, f"{m.connector}.{name}: uses undeclared {sorted(used - declared)}"
        assert declared <= used, f"{m.connector}.{name}: declared but unused {sorted(declared - used)}"


@pytest.mark.parametrize("m", MANIFESTS, ids=IDS)
def test_param_patterns_compile_and_defaults_fit(m):
    kinds = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}
    for name, spec in _actions(m):
        for pname, param in spec.params.items():
            where = f"{m.connector}.{name}.{pname}"
            if param.pattern:
                re.compile(param.pattern)
                if param.default is not None:
                    assert re.fullmatch(param.pattern, str(param.default)), f"{where}: the default does not fit"
            if param.default is not None:
                assert isinstance(param.default, kinds[param.type]), f"{where}: default is not a {param.type}"
            assert not (param.required and param.default is not None), f"{where}: required with a default"


# Params put in URL paths on purpose with slashes (owner/name, a prefix) or encoded otherwise.
PATH_ON_PURPOSE = {
    ("http", "url"),
    ("github", "repo"),
    ("fhir", "base"),
    ("fhir", "type"),
    ("bamboohr", "start"),
    ("mailchimp", "list_id"),
}


@pytest.mark.parametrize("m", MANIFESTS, ids=IDS)
def test_a_param_in_a_url_path_cannot_change_the_path(m):
    """{{ params.x }} before an address's ? needs url_encode or a pattern, or "../" could reach another call."""
    loose = []
    for name, spec in _actions(m):
        path = spec.url.split("?")[0]
        if "://" in path:
            path = path.split("://", 1)[1].split("/", 1)[-1]
        for pname in PATH_PARAM.findall(path):
            param = spec.params.get(pname)
            safe = param and (param.url_encode or param.pattern or param.type in ("integer", "number", "boolean"))
            if param and not safe and (m.connector, pname) not in PATH_ON_PURPOSE:
                loose.append(f"{name}.{pname}")
    assert not loose, f"{m.connector}: path params without url_encode or a pattern: {loose}"


@pytest.mark.parametrize("m", MANIFESTS, ids=IDS)
def test_list_actions_describe_their_items_and_picks_use_described_fields(m):
    for name, spec in m.actions.items():
        if spec.returns == "list":
            assert spec.item_fields, f"{m.connector}.{name}: a list without item_fields"
    for pick_name, pick in m.picks.items():
        fields = set(m.actions[pick.action].item_fields)
        for path in (pick.value, pick.label):
            if path:
                assert path.split(".")[0] in fields, f"{m.connector}.{pick_name}: {path} is not in item_fields"


# These providers set access on the app page, not with scopes.
APP_SET_ACCESS = {"basecamp", "box", "clio", "freeagent", "gusto", "ringcentral"}


@pytest.mark.parametrize("m", MANIFESTS, ids=IDS)
def test_addresses_are_https_and_logins_are_explained(m):
    assert m.base_url == "" or m.base_url.startswith(("https://", "{{")), m.base_url  # "": each action has an address
    if m.connector != "ai_provider" and m.auth.type != "none":
        assert m.help and all(m.help), f"{m.connector}: no help text"
        assert (
            m.help_url == "" or m.help_url.startswith("https://") or m.connector == "hashavshevet"
        )  # its docs: http only
    for name, spec in _actions(m):
        assert spec.title.strip(), f"{m.connector}.{name}: no title"
        assert spec.url.startswith(("/", "https://", "{{")) or spec.url == "", f"{m.connector}.{name}: {spec.url}"
    if m.auth.type == "oauth2":
        assert m.auth.authorize_url.startswith("https://") and m.auth.token_url.startswith("https://")
        if m.connector not in APP_SET_ACCESS:
            assert m.auth.scopes, f"{m.connector}: an OAuth connector with no scopes"
    if m.auth.type == "session":
        assert m.auth.session and m.auth.session.fields


def test_the_yaml_files_are_plain_english_text_and_carry_a_provider_line():
    for path in sorted(Path(BUILT_IN).glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        bad = [c for c in text if ord(c) > 127]
        assert not bad, f"{path.name}: non-English characters {sorted(set(bad))}"
        first = text.splitlines()[0]
        if first.startswith("# Provider:"):
            assert not RESTRICTED_NAMES.search(first), f"{path.name}: {first}"
            assert re.search(r"Checked 20\d\d-\d\d-\d\d against the restricted-country list\.$", first), path.name
            assert "Ukraine" not in first, f"{path.name}: Ukraine is on the review list"


def test_catalog_loading_is_quick():
    import time

    start = time.perf_counter()
    ConnectorCatalog(httpx.AsyncClient()).load()
    assert time.perf_counter() - start < 15
