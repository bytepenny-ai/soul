"""A connected inbox as a source of new emails: reading and skip rules, the optional deploy choice (nothing read
unless picked), and an email becoming a ticket. Outlook and GitLab are pretended."""

import base64

import httpx
import pytest

from app.domain.records import Connection
from app.domain.runs import RunStatus
from app.engine.mailbox_actions import GmailBox, OutlookBox, Reader
from app.usecases.deploy_service import DeployError
from tests.test_usecase_deploy import ANSWERS, T
from tests.test_usecase_deploy import soul as _soul  # noqa: F401  (the fixture)

HEBREW = "\u05e9\u05dc\u05d5\u05dd"


def _outlook(id: str, sender: str, headers: list[dict] | None = None, text: str = "My printer is broken.") -> dict:
    return {
        "id": id,
        "subject": f"Help {id}",
        "from": {"emailAddress": {"name": "Dana Levi", "address": sender}},
        "body": {"contentType": "text", "content": text},
        "receivedDateTime": "2026-12-02T09:00:00Z",
        "internetMessageHeaders": headers or [],
    }


MESSAGES = {
    "m1": _outlook("m1", "Dana@Example.test", text=f"{HEBREW}\r\n\r\n\r\n\r\nthanks"),
    "m2": _outlook("m2", "robot@example.test", [{"name": "Auto-Submitted", "value": "auto-replied"}]),
    "m3": _outlook("m3", "support@acme.test"),
}


@pytest.fixture
async def soul(_soul):  # noqa: F811
    inner = _soul.fake.handle

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.microsoft.com":
            _soul.fake.calls.append(request)
            path = request.url.path
            if path.endswith("/mailFolders/inbox/messages"):
                return httpx.Response(200, json={"value": [{"id": i} for i in MESSAGES]})
            return httpx.Response(200, json=MESSAGES[path.rsplit("/", 1)[1]])
        return inner(request)

    real = _soul.broker.secret_for

    async def secret_for(tenant_id, connection_id, connector, *args, **kwargs) -> dict:
        if connector == "microsoft365":  # the sign-in isn't tested here
            return {"access_token": "token"}
        return await real(tenant_id, connection_id, connector, *args, **kwargs)

    _soul.http._transport = httpx.MockTransport(handle)
    _soul.broker.secret_for = secret_for
    _soul.mail_connection = Connection(T, "microsoft365", "Support mailbox", secret=b"")
    await _soul.storage.connections.save(_soul.mail_connection)
    return _soul


def test_a_person_s_email_is_read_and_an_automatic_one_is_skipped():
    person = Reader.normalize(
        {"sender": '"Dana Levi" <Dana@Example.test>', "subject": " Hi  there ", "text": "a\n\n\n\nb"}
    )
    assert (person["name"], person["email"], person["subject"], person["message"]) == (
        "Dana Levi",
        "dana@example.test",
        "Hi there",
        "a\n\nb",
    )
    for sender, headers, why in (
        ("noreply@x.test", {}, "automatic sender"),
        ("mailer-daemon@x.test", {}, "automatic sender"),
        ("a@x.test", {"auto-submitted": "auto-replied"}, "automatic message"),
        ("a@x.test", {"precedence": "bulk"}, "automatic message"),
        ("a@x.test", {"list-id": "<news.x.test>"}, "mailing list"),
        ("support@acme.test", {}, "own address"),
        ("", {}, "no sender"),
    ):
        out = Reader.normalize({"sender": sender, "headers": headers}, "support@acme.test")
        assert out["skip"] and why in out["reason"], (sender, out)
    assert Reader.normalize({"sender": "a@x.test", "headers": {"auto-submitted": "no"}})["skip"] is False


async def test_gmail_text_is_found_in_nested_parts_and_decoded():
    def data(text: str) -> dict:
        return {"data": base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")}

    message = {
        "internalDate": "1",
        "payload": {
            "headers": [{"name": "From", "value": "Dana <d@x.test>"}, {"name": "Subject", "value": "Help"}],
            "mimeType": "multipart/mixed",
            "parts": [{"mimeType": "multipart/alternative", "parts": [
                {"mimeType": "text/html", "body": data("<p>html</p>")},
                {"mimeType": "text/plain", "body": data(f"{HEBREW} plain")},
            ]}],
        },
    }  # fmt: skip

    async def run(name, fields):
        return {"body": message} if name == "gmail_get" else {"value": {"messages": [{"id": "g1"}]}}

    raw = await GmailBox(run).read("g1")
    assert raw["text"] == f"{HEBREW} plain" and raw["sender"].endswith("<d@x.test>") and raw["subject"] == "Help"
    assert await GmailBox(run).recent(5) == [{"id": "g1"}]
    message["payload"]["parts"][0]["parts"].pop()  # only an HTML part left
    assert (await GmailBox(run).read("g1"))["text"].strip() == "html"


async def test_outlook_is_listed_and_read_through_its_own_actions(soul):
    async def run(name, fields):
        return await soul.actions.get(f"microsoft365.{name}").run(_context(soul), fields)

    box = OutlookBox(run)
    assert [m["id"] for m in await box.recent(10)] == ["m1", "m2", "m3"]
    read = await box.read("m1")
    assert read["sender"].endswith("<Dana@Example.test>") and read["subject"] == "Help m1"
    asked = [c.url.path for c in soul.fake.calls if c.url.host == "graph.microsoft.com"]
    assert asked[0].endswith("/mailFolders/inbox/messages") and asked[1].endswith("/messages/m1")
    assert soul.fake.calls[-1].headers["Prefer"] == 'outlook.body-content-type="text"'


def _context(soul):
    from app.engine.actions import ActionContext

    return ActionContext(T, "run", "step", soul.mail_connection.id, soul.broker)


async def test_the_mailbox_is_used_only_when_it_is_picked(soul):
    form = await soul.deployer.form(T, "helpdesk")
    mailbox = next(s for s in form.slots if s.slot == "mailbox")
    assert mailbox.opt_in and [c.id for c in mailbox.connections] == [soul.mail_connection.id]
    plain = await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")  # connected but not picked
    assert "helpdesk-mail-in" not in plain.workflows and [t.kind for t in plain.triggers] == ["webhook", "poll", "poll"]
    picked = await soul.deployer.deploy(T, "helpdesk", ANSWERS, {"mailbox": soul.mail_connection.id}, "admin")
    assert "helpdesk-mail-in" in picked.workflows and [t.kind for t in picked.triggers].count("poll") == 3
    [watch] = [t for t in await soul.storage.triggers.list(T) if t.workflow_name == "helpdesk-mail-in"]
    assert watch.config["use"] == "mailbox.recent" and watch.config["connection"] == soul.mail_connection.id
    with pytest.raises(DeployError, match="can't fill"):
        await soul.deployer.deploy(T, "helpdesk", ANSWERS, {"mailbox": "nope"}, "admin")
    off = await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")  # updating without it turns it off
    assert "helpdesk-mail-in" not in off.workflows
    assert not [t for t in await soul.storage.triggers.list(T) if t.workflow_name == "helpdesk-mail-in"]


async def test_a_new_email_becomes_a_ticket_and_automatic_mail_does_not(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {"mailbox": soul.mail_connection.id}, "admin")
    for item in ("m1", "m2", "m3"):
        run = await soul.runs.start(T, "helpdesk-mail-in", {"item": {"id": item}}, "poll")
        await soul.worker.drain()
        assert (await soul.runs.get(T, run.id))[0].status is RunStatus.SUCCEEDED
    await soul.worker.drain()
    [ticket] = soul.fake.gitlab("POST", "/issues")  # m2 auto-reply, m3 from the helpdesk itself
    assert ticket["title"] == "Help m1" and "Customer email: dana@example.test" in ticket["description"]
    assert ticket["description"].endswith(f"{HEBREW}\n\nthanks")
    assert [m["to"][0]["email"] for m in soul.fake.sent()] == ["dana@example.test"]  # the confirmation
