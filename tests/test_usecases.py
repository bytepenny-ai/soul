"""Use-case templates: files load, name only real connectors, and the fit check says ready / needs / missing."""

import httpx
import pytest

from app.config import Settings
from app.connectors.catalog import ConnectorCatalog
from app.domain.records import DEFAULT_TENANT_ID, Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from app.usecases.catalog import UseCaseCatalog
from app.usecases.fit import FitCheck
from tests.conftest import FAST_KDF, PASSPHRASE


@pytest.fixture
def connectors() -> ConnectorCatalog:
    return ConnectorCatalog(httpx.AsyncClient()).load()


def test_built_in_templates_load_cleanly(connectors):
    catalog = UseCaseCatalog(connectors).load()
    assert catalog.problems == []
    assert {"helpdesk", "crm", "vacation_rental"} <= set(catalog.templates)


def test_a_template_naming_an_unknown_connector_is_skipped(connectors, tmp_path):
    (tmp_path / "broken.yaml").write_text(
        "template: broken\ntitle: B\ndescription: d\nslots:\n  s:\n    title: S\n    connectors: [nope]\n"
    )
    catalog = UseCaseCatalog(connectors, [tmp_path]).load()
    assert catalog.templates == {} and "nope" in catalog.problems[0]


def test_a_template_must_match_its_file_name(connectors, tmp_path):
    (tmp_path / "other.yaml").write_text(
        "template: broken\ntitle: B\ndescription: d\nslots:\n  s:\n    title: S\n    connectors: [slack]\n"
    )
    assert "file name" in UseCaseCatalog(connectors, [tmp_path]).load().problems[0]


def test_fit_check_states(connectors):
    helpdesk = UseCaseCatalog(connectors).load().templates["helpdesk"]
    check = FitCheck(connectors)
    nothing = check.check(helpdesk, [])
    assert nothing.status == "needs_connection"
    assert {s.key: s.state for s in nothing.slots} == {
        "ticket_store": "fillable",
        "mail_out": "fillable",
        "mailbox": "fillable",  # an IMAP mailbox can connect
    }
    half = check.check(helpdesk, ["gitlab"])
    assert half.status == "needs_connection"
    full = check.check(helpdesk, ["gitlab", "brevo"])
    assert full.status == "ready"
    assert [c.connector for c in full.slots[0].choices if c.connected] == ["gitlab"]


def test_a_service_without_a_login_is_always_ready(connectors, tmp_path):
    (tmp_path / "w.yaml").write_text(
        "template: w\ntitle: W\ndescription: d\nslots:\n  s:\n    title: S\n    connectors: [web]\n"
    )
    template = UseCaseCatalog(connectors, [tmp_path]).load().templates["w"]
    slot = FitCheck(connectors).check(template, []).slots[0]
    assert (slot.state, slot.choices[0].no_account) == ("ready", True)


def test_the_calendar_login_field_is_called_ical_link(connectors):
    assert connectors.get("ical").auth.labels == {"token": "iCal link"}


def test_a_calendar_link_is_a_connection_per_listing(connectors):
    rental = UseCaseCatalog(connectors).load().templates["vacation_rental"]
    check = FitCheck(connectors)
    assert check.check(rental, []).slots[0].state == "fillable"
    assert check.check(rental, ["ical"]).slots[0].state == "ready"


def test_fit_check_missing_when_no_connector_exists(connectors, tmp_path):
    (tmp_path / "x.yaml").write_text(
        "template: x\ntitle: X\ndescription: d\nslots:\n  s:\n    title: S\n    connectors: [slack]\n"
    )
    template = UseCaseCatalog(connectors, [tmp_path]).load().templates["x"]
    template.slots["s"].connectors = ["gone"]  # a connector removed after loading
    assert FitCheck(connectors).check(template, []).status == "missing"


@pytest.fixture
async def api(storage, tmp_path):
    settings = Settings(data_dir=tmp_path, worker_concurrency=0, api_token="test-token")
    soul = SoulRuntime(settings, storage=storage, http=httpx.AsyncClient(), kdf=FAST_KDF)
    await storage.tenants.ensure(Tenant("Default", id=DEFAULT_TENANT_ID))
    app = create_app(settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(settings)
    headers = {"Authorization": "Bearer test-token", "X-Soul-Actor": "dana"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul", headers=headers) as c:
        yield c
    await soul.http.aclose()


async def test_api_lists_templates_and_follows_connections(api):
    first = {t["template"]: t for t in (await api.get("/api/usecases")).json()}
    assert first["helpdesk"]["status"] == "needs_connection"
    await api.post("/api/vault/initialize", json={"passphrase": PASSPHRASE})
    for connector, secret in (("gitlab", {"token": "x", "host": "gitlab.com"}), ("brevo", {"token": "y"})):
        made = await api.post("/api/connections", json={"connector": connector, "name": "c", "secret": secret})
        assert made.status_code == 201, made.text
    one = (await api.get("/api/usecases/helpdesk")).json()
    assert one["status"] == "ready"
    assert (await api.get("/api/usecases/nope")).status_code == 404


async def test_templates_still_being_built_are_not_listed(api):
    names = {t["template"] for t in (await api.get("/api/usecases")).json()}
    assert names == {"helpdesk", "crm", "market_360", "prospects", "website_agent", "whatsapp_agent"}
    # vacation_rental exists but is hidden (listed: false)
    assert (await api.get("/api/usecases/vacation_rental")).status_code == 404
