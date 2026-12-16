"""Israeli connectors: Priority (OData keys in the URL path), Hashavshevet/WizCloud (daily session token),
Morning/Green Invoice (hourly token, sandbox hosts) and Tax Authority allocation numbers (OAuth per environment).
No real calls."""

import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.connectors.catalog import ConnectorCatalog
from app.connectors.http_action import HttpAction
from app.connectors.session_tokens import SESSION_TOKENS
from app.domain.records import DEFAULT_TENANT_ID as T
from app.engine.actions import ActionContext, ActionError
from app.services.connection_test import TypedSecret
from app.vault.oauth import OAuthError, OAuthFlow

WIZ = {"token": "key-1", "server": "lb1.wizcloud.co.il", "db_name": "wizdb7"}


class WizCloud:
    """A session token per sign-in; only the newest is accepted."""

    def __init__(self) -> None:
        self.sign_ins = 0
        self.calls: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/createSession/"):
            assert request.url.path == "/createSession/key-1/wizdb7"
            self.sign_ins += 1
            return httpx.Response(200, json={"wizAuthToken": f"s{self.sign_ins}"})
        self.calls.append(request)
        if request.headers["Authorization"] != f"Bearer s{self.sign_ins}":
            return httpx.Response(401, text="invalid token")
        return httpx.Response(200, json=[{"dbname": "wizdb7"}])


def _action(catalog: ConnectorCatalog, connector: str, name: str) -> HttpAction:
    manifest = catalog.get(connector)
    spec = manifest.test if name == "test" else manifest.actions[name]
    return HttpAction(manifest, name, spec, catalog.client)


@pytest.fixture(autouse=True)
def fresh_sessions():
    SESSION_TOKENS._tokens.clear()


async def test_wizcloud_signs_in_once_and_again_when_the_session_ends():
    wiz = WizCloud()
    catalog = ConnectorCatalog(httpx.AsyncClient(transport=httpx.MockTransport(wiz.handle))).load()
    test = _action(catalog, "hashavshevet", "test")
    context = ActionContext(T, "r", "s", "c1", TypedSecret(WIZ))
    assert (await test.run(context, {}))["body"] == [{"dbname": "wizdb7"}]
    await test.run(context, {})
    assert (
        wiz.sign_ins == 1 and str(wiz.calls[0].url) == "https://lb1.wizcloud.co.il/CompanyListToTokenApi/TokenCompanies"
    )
    wiz.sign_ins += 1  # session ended: the cached token fails once, then a new one is used
    assert (await test.run(context, {}))["status"] == 200 and wiz.sign_ins == 3


async def test_a_refused_wizcloud_key_is_said_plainly():
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="iligal token")

    catalog = ConnectorCatalog(httpx.AsyncClient(transport=httpx.MockTransport(refuse))).load()
    with pytest.raises(ActionError, match="login was refused"):
        await _action(catalog, "hashavshevet", "test").run(ActionContext(T, "r", "s", "c1", TypedSecret(WIZ)), {})


def test_priority_keys_and_forms_cant_leave_the_path():
    catalog = ConnectorCatalog(httpx.AsyncClient()).load()
    get = _action(catalog, "priority", "get")
    secret = {"username": "api", "password": "pw", "host": "erp.acme.test", "ini": "tabula.ini", "company": "demo"}
    request = get._request({"params": get._checked({"form": "CUSTOMERS", "key": "C1000"})}, secret)
    assert str(request.url) == "https://erp.acme.test/odata/Priority/tabula.ini/demo/CUSTOMERS('C1000')"
    for bad in ({"form": "CUSTOMERS", "key": "x')/../ORDERS('1"}, {"form": "customers?x", "key": "1"}):
        with pytest.raises(ActionError, match="expected form"):
            get._checked(bad)
    listing = _action(catalog, "priority", "list")
    query = urlsplit(str(listing._request({"params": listing._checked({"form": "ORDERS"})}, secret).url)).query
    assert parse_qs(query) == {"$top": ["100"]}  # empty options left out


async def test_tax_authority_sign_in_uses_the_chosen_environment(storage, vault):
    http = httpx.AsyncClient()
    flow = OAuthFlow(ConnectorCatalog(http).load(), storage, vault, http)
    client = {"client_id": "app", "client_secret": "shh", "environment": "tsandbox"}
    _, url = await flow.start(T, "israel_invoices", "ITA", client, "https://p.test/cb", actor="dana")
    assert url.startswith("https://openapi.taxes.gov.il/shaam/tsandbox/longtimetoken/oauth2/authorize?")
    assert parse_qs(urlsplit(url).query)["scope"] == ["scope"]
    with pytest.raises(OAuthError, match="one of: tsandbox, production"):
        await flow.start(T, "israel_invoices", "ITA", {**client, "environment": "staging"}, "https://p.test/cb", "dana")
    await http.aclose()


async def test_an_allocation_request_and_the_test_call():
    seen: list[dict] = []

    def ita(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if request.url.path.endswith("/details"):
            return httpx.Response(400, json={"status": 400, "message": {"errors": [{"code": 431}]}})
        return httpx.Response(
            200, json={"status": 200, "message": "Invoice approved", "confirmation_number": "2024123", "approved": True}
        )

    catalog = ConnectorCatalog(httpx.AsyncClient(transport=httpx.MockTransport(ita))).load()
    secret = {"access_token": "at", "environment": "production"}
    context = ActionContext(T, "r", "s", "c1", TypedSecret(secret))
    params = {
        "invoice_id": "INV-1",
        "invoice_type": 305,
        "vat_number": 123456782,
        "user_name": "dana",
        "invoice_reference_number": "1001",
        "customer_vat_number": 987654321,
        "invoice_date": "2026-11-20",
        "invoice_issuance_date": "2026-11-20",
        "accounting_software_number": 555,
        "amount_before_discount": 12000,
        "payment_amount": 12000,
        "vat_amount": 2160,
        "payment_amount_including_vat": 14160,
    }
    result = await _action(catalog, "israel_invoices", "request_number").run(context, params)
    assert result["value"] == {"approved": True, "confirmation_number": "2024123", "message": "Invoice approved"}
    assert seen[0]["Discount"] == 0 and "branch_id" not in seen[0] and seen[0]["invoice_type"] == 305
    assert (await _action(catalog, "israel_invoices", "test").run(context, {}))["status"] == 400  # login accepted


async def test_morning_signs_in_with_json_on_the_chosen_environment():
    seen: list[httpx.Request] = []

    def morning(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/idp/v1/oauth/token":
            body = json.loads(request.content)
            assert body == {"grant_type": "client_credentials", "client_id": "id-1", "client_secret": "sec"}
            return httpx.Response(200, json={"accessToken": "jwt-1", "tokenType": "Bearer", "expiresAt": 0})
        assert request.headers["Authorization"] == "Bearer jwt-1"
        return httpx.Response(
            201,
            json={
                "id": "d-1",
                "number": 40034,
                "url": "https://x",
                "taxAuthorityConfirmationInitiated": True,
                "taxAuthorityConfirmationLastError": 0,
            },
        )

    catalog = ConnectorCatalog(httpx.AsyncClient(transport=httpx.MockTransport(morning))).load()
    manifest = catalog.get("morning")
    assert manifest.auth.secret_fields == ["client_id", "client_secret", "environment"]
    assert manifest.auth.choices == {"environment": ["production", "sandbox"]}
    secret = {"client_id": "id-1", "client_secret": "sec", "environment": "sandbox"}
    context = ActionContext(T, "r", "s", "c1", TypedSecret(secret))
    params = {"type": 305, "client": {"name": "Acme"}, "income": [{"description": "x", "quantity": 1, "price": 10}]}
    result = await _action(catalog, "morning", "create_document").run(context, params)
    assert result["value"]["number"] == 40034 and result["value"]["tax_authority_requested"] is True
    assert [str(r.url) for r in seen] == [
        "https://api.sandbox.morning.dev/idp/v1/oauth/token",
        "https://sandbox.d.greeninvoice.co.il/api/v1/documents",
    ]
    assert json.loads(seen[1].content)["lang"] == "he" and "payment" not in json.loads(seen[1].content)
