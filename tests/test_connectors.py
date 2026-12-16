"""connectors/catalog/*.yaml: every connector loads, and every action builds a sound request from sample inputs (host,
auth, templates). No real API calls."""

import json
import re

import httpx
import pytest

from app.connectors.catalog import ConnectorCatalog
from app.connectors.http_action import HttpAction
from app.templating import Template

SAMPLE = {"string": "s", "number": 1.5, "integer": 7, "boolean": True, "object": {"k": "v"}, "array": [["a", 1]]}
SECRET = {
    "token": "tok",
    "username": "AC123",
    "password": "pw",
    "access_token": "at",
    "subdomain": "acme",
    "domain": "acme",
    "site": "acme",
    "shop": "acme",
    "instance": "acme",
    "realm_id": "99",
    "tenant_id": "t-1",
    "host": "erp.acme.test",
    "ini": "tabula.ini",
    "company": "demo",
    "server": "lb1.wizcloud.co.il",
    "db_name": "wizdb1",
    "environment": "tsandbox",
    "session_token": "st",
    "region": "eu-central-1",
    "access_key_id": "AKIDEXAMPLE",
    "secret_access_key": "secret",
    "subscription_id": "sub-1",
    "client_id": "cid",
    "client_secret": "cs",
    "dc": "us21",
    "app_id": "appid",
    "email": "me@acme.test",
    "zone": "eu1.make.com",
    "shard": "au1",
    "store_hash": "abc123",
    "space_id": "sp1",
    "app_key": "appkey",
    "administration_id": "123456",
    "project_id": "proj1",
    "company_id": "co1",
    "developer_token": "devtok",
    "login_customer_id": "1234567890",
    "account_sid": "IR123",
    "pixel_id": "px1",
    "key": "k1",
    "phone_number_id": "1234567890",
    "account_id": "acc1",
    "project": "abcdefgh",
    "site_id": "site-1",
    "cloud_name": "demo",
    "collection": "articles",
    "service_plan_id": "plan1",
    "tm_username": "acme",
    "organization_id": "1001",
    "org_id": "2002",
    "user_id": "u1",
    "refresh_token": "rt",
    "base_host": "na3.docusign.net",
    "checkout_host": "checkout-test.adyen.com",
    "merchant_code": "MC123",
    "pod": "na1",
    "organization": "acme",
    "region_host": "api.klarna.com",
    "network": "eth-mainnet",
}


def _fitting(spec) -> object:
    """A sample value fitting the param (pattern, else type)."""
    if not spec.pattern:
        return SAMPLE[spec.type]
    samples = ("ABC", "123", "https://example.test", "https://example.test/feed", "0123456789abcdef" * 2,
               "i-0abc1234def", "appABCDEFGHIJ1234", "recABCDEFGHIJ1234", "2026-11-01", "0123456789",
               "01234567-89ab-cdef-0123-456789abcdef", "d-" + "0123456789abcdef" * 2, "example.com",
               "power_on", "poweron", "boot", "start", "text/plain", "subscribed", "HTML",
               "0123456789abcdef01234567", "0123456789abcdefghij012345", "972501234567", "comment", "user", "pending",
               "active", "t3_abc123", "accounts/pub-123", "act_123",
               "https://api.calendly.com/users/ABC", "secured", "sofr", "v2/accounting/od/avg_interest_rates",
               "en.wikipedia", "20261101", "compact", "github", "BTC-USD",
               "0123456789abcdef0123456789abcdef01234567", "trk_0123456789abcdef0123", "ws-ABCDEFGHIJ12345",
               "32.08,34.78", "pay_abc123", "0x" + "0123456789abcdef" * 2 + "01234567")  # fmt: skip
    return next(v for v in samples if re.fullmatch(spec.pattern, v))


def _actions() -> list[HttpAction]:
    catalog = ConnectorCatalog(httpx.AsyncClient()).load()
    return [
        HttpAction(m, name, spec, catalog.client)
        for m in catalog.manifests.values()
        if m.driver == "http"  # database and SFTP: test_native_connectors.py
        for name, spec in [*m.actions.items(), *([("test", m.test)] if m.test else [])]
    ]


def test_the_catalog_has_the_first_wave():
    connectors = {a.manifest.connector for a in _actions()}
    for expected in (
        "google",
        "microsoft365",
        "slack",
        "hubspot",
        "salesforce",
        "zendesk",
        "freshdesk",
        "jira",
        "github",
        "stripe",
        "quickbooks",
        "xero",
        "notion",
        "shopify",
        "pipedrive",
        "monday",
        "asana",
        "twilio",
        "http",
        "priority",
        "hashavshevet",
        "israel_invoices",
        "morning",
        "hackernews",
        "devto",
        "stackexchange",
        "discourse",
        "rss",
        "web",
        "gitlab",
        "cloudflare",
        "calcom",
        "paypal",
        "nocodb",
        "supabase",
        "grist",
        "coda",
        "zammad",
        "chatwoot",
        "resend",
        "postmark",
        "typeform",
        "brevo",
        "mailerlite",
        "plausible",
        "posthog",
        "zulip",
        "mattermost",
        "frappe",
        "mollie",
        "pagerduty",
        "square",
        "attio",
        "directus",
        "qonto",
        "gocardless",
        "holded",
        "tally",
        "sentry",
        "betterstack",
        "shippo",
        "sendcloud",
        "hibob",
        "gong",
        "similarweb",
        "lusha",
        "cloudinary",
        "wix",
        "jfrog",
        "dropbox",
        "paddle",
        "vercel",
        "netlify",
        "render",
        "circleci",
        "pandadoc",
        "strapi",
        "mailjet",
        "clicksend",
        "lemonsqueezy",
        "guesty",
        "hostaway",
        "lodgify",
        "cloudbeds",
        "amadeus",
        "tripadvisor",
        "acuity",
        "ical",
    ):
        assert expected in connectors


@pytest.mark.parametrize("action", _actions(), ids=lambda a: a.key)
def test_every_action_builds_a_request(action: HttpAction):
    params = {name: _fitting(spec) for name, spec in action.spec.params.items()}
    if action.key == "http.request":
        params["url"] = "https://example.test/x"
    secret = {**SECRET, "environment": next(iter(action.manifest.environments), SECRET["environment"])}
    if action.manifest.base_url == "{{ secret.token }}":  # the login is the whole address
        secret["token"] = "https://example.test/cal.ics?s=tok"
    request = action._request({"params": action._checked(params)}, secret)
    assert request.url.scheme == "https" and "{{" not in str(request.url)
    auth = action.manifest.auth
    if auth.type in ("bearer", "oauth2"):
        assert request.headers["Authorization"].startswith("Bearer ")
    elif auth.type == "session":
        assert request.headers[auth.session.header] == auth.session.prefix + "st"
    elif auth.type == "basic":
        assert request.headers["Authorization"].startswith("Basic ")
    elif auth.type == "api_key":
        assert "tok" in (request.headers.get(auth.header, "") + str(request.url))
    if request.content and request.headers.get("content-type") == "application/json":
        assert "{{" not in json.dumps(json.loads(request.content))


def test_gmail_builds_a_base64url_email():
    action = next(a for a in _actions() if a.key == "google.gmail_send")
    request = action._request({"params": {"to": "a@b.c", "subject": "Hi", "text": "Body"}}, SECRET)
    raw = json.loads(request.content)["raw"]
    import base64

    message = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    assert message.startswith("To: a@b.c\r\nSubject: Hi\r\n") and message.endswith("\r\n\r\nBody")


def test_templates_keep_types_and_encode():
    scope = {"params": {"n": 3, "rows": [[1]]}}
    assert Template.render({"x": "{{ params.n }}", "y": "n={{ params.n }}"}, scope) == {"x": 3, "y": "n=3"}
    assert Template.render({"$json": "{{ params.rows }}"}, scope) == "[[1]]"


def test_devto_tags_go_in_lower_case():
    """dev.to's "AI" is an old tag; "ai" is the used one."""
    action = next(a for a in _actions() if a.key == "devto.latest_articles")
    request = action._request({"params": action._checked({"tag": "AI", "limit": 5})}, {})
    assert request.url.params["tag"] == "ai" and request.url.path.endswith("/articles/latest")


def test_lower_leaves_what_isnt_text():
    from app.templating import Template

    assert Template.render({"$lower": "{{ a }}"}, {"a": "MiXed"}) == "mixed"
    assert Template.render({"$lower": "{{ a }}"}, {"a": 5}) == 5


def test_github_issues_leave_pull_requests_out_unless_asked():
    action = next(a for a in _actions() if a.key == "github.list_issues")
    listed = [{"number": 1, "title": "Bug"}, {"number": 2, "title": "Bump numpy", "pull_request": {"url": "x"}}]
    response = httpx.Response(200, json=listed, request=httpx.Request("GET", "https://api.github.com/x"))
    issues = action._result(response, action._checked({"repo": "a/b"}))["value"]
    assert [i["number"] for i in issues] == [1]
    everything = action._result(response, action._checked({"repo": "a/b", "include_pull_requests": True}))["value"]
    assert [i["number"] for i in everything] == [1, 2]


def _built(key: str, params: dict):
    action = next(a for a in _actions() if a.key == key)
    return action._request({"params": action._checked(params)}, SECRET)


def test_an_api_key_can_have_a_prefix_and_a_second_header():
    request = _built("zammad.get_ticket", {"id": 3})
    assert request.headers["Authorization"] == "Token token=tok"
    assert str(request.url) == "https://erp.acme.test/api/v1/tickets/3"
    request = _built("supabase.select_rows", {"table": "tickets"})
    assert request.headers["apikey"] == "tok" and request.headers["Authorization"] == "Bearer tok"


# Connectors older than the provider rule; newer ones name their provider.
LEGACY = frozenset(
    {
        "ai_provider",
        "airtable",
        "asana",
        "aws",
        "azure",
        "calcom",
        "calendly",
        "clickup",
        "cloudflare",
        "devto",
        "digitalocean",
        "discord",
        "discourse",
        "freshdesk",
        "github",
        "gitlab",
        "google",
        "hackernews",
        "hashavshevet",
        "hetzner",
        "http",
        "hubspot",
        "intercom",
        "israel_invoices",
        "jira",
        "linear",
        "linode",
        "mailchimp",
        "mailgun",
        "microsoft365",
        "monday",
        "morning",
        "notion",
        "paypal",
        "pipedrive",
        "priority",
        "quickbooks",
        "rss",
        "salesforce",
        "sendgrid",
        "shopify",
        "slack",
        "stackexchange",
        "stripe",
        "trello",
        "twilio",
        "vultr",
        "web",
        "webhook",
        "whatsapp",
        "woocommerce",
        "xero",
        "zendesk",
        "zoom",
    }
)


def test_every_new_connector_names_its_provider_and_country():
    from pathlib import Path

    folder = Path(__file__).parent.parent / "app" / "connectors" / "catalog"
    for path in sorted(folder.glob("*.yaml")):
        if path.stem not in LEGACY:
            assert re.search(r"^# Provider: .+, .+\. Checked \d{4}-\d{2}-\d{2}", path.read_text(), re.M), path.name
