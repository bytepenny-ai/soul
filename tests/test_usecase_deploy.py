"""Deploying the helpdesk: what a deploy creates, and each workflow end to end against pretend GitLab and Brevo."""

import json

import httpx
import pytest

from app.config import Settings
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.runtime import SoulRuntime
from app.usecases.deploy_service import DeployError
from tests.conftest import FAST_KDF, PASSPHRASE

T = "a" * 32
ANSWERS = {"ticket_target": "acme/helpdesk", "from_email": "support@acme.test", "from_name": "Acme Support"}
ISSUE = {
    "id": 7,
    "title": "Printer broken",
    "description": "Customer email: dana@example.test\nCustomer name: Dana\n\nIt prints blank pages.",
    "labels": ["Action::Reply", "Status::New"],
}


class FakeServices:
    """GitLab and Brevo, recording every call."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.notes: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if request.url.host == "api.brevo.com":
            return httpx.Response(201, json={"messageId": "<m1@brevo>"})
        if path.endswith("/notes") and request.method == "GET":
            return httpx.Response(200, json=self.notes)
        if path.endswith("/notes"):
            return httpx.Response(201, json={"id": 99})
        if request.method == "POST":
            return httpx.Response(201, json={"iid": 7, "web_url": "https://gitlab.com/acme/helpdesk/-/issues/7"})
        return httpx.Response(200, json={"state": "opened", "labels": []})

    def sent(self) -> list[dict]:
        return [json.loads(c.content) for c in self.calls if c.url.host == "api.brevo.com"]

    def gitlab(self, method: str, ending: str) -> list[dict]:
        return [
            json.loads(c.content or b"{}")
            for c in self.calls
            if c.url.host == "gitlab.com" and c.method == method and c.url.path.endswith(ending)
        ]


@pytest.fixture
async def soul(storage, tmp_path):
    fake = FakeServices()
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="admin"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)),
        kdf=FAST_KDF,
    )
    runtime.fake = fake
    await runtime.storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    await runtime.connections.create(T, "gitlab", "GitLab", {"token": "glpat-x", "host": "gitlab.com"}, actor="admin")
    await runtime.connections.create(T, "brevo", "Brevo", {"token": "xkeysib-x"}, actor="admin")
    yield runtime
    await runtime.http.aclose()


async def _run(soul, workflow: str, payload: dict):
    run = await soul.runs.start(T, workflow, payload, actor="admin")
    await soul.worker.drain()
    return (await soul.runs.get(T, run.id))[0]


async def test_a_deploy_creates_the_workflows_and_triggers_and_a_record(soul):
    done = await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    assert done.workflows == [
        "helpdesk-new-ticket",
        "helpdesk-replies",
        "helpdesk-closed",
        "helpdesk-reply-now",
        "helpdesk-update-ticket",
        "helpdesk-add-note",
        "helpdesk-edit-note",
        "helpdesk-delete-note",
        "helpdesk-ai-draft",
    ]
    assert [t.kind for t in done.triggers] == ["webhook", "poll", "poll"]
    assert done.triggers[0].webhook_path.startswith("/hooks/") and done.triggers[1].webhook_path is None
    [record] = await soul.storage.deployments.list(T)
    assert record.settings["reply_to"] == "support@acme.test"  # empty reply-to follows the sender
    assert len(await soul.storage.triggers.list(T)) == 3
    again = await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")  # a second deploy updates in place
    assert again.updated is True and [t.id for t in again.triggers] == [t.id for t in done.triggers]
    assert all(t.webhook_path is None for t in again.triggers)  # the webhook address did not change
    assert len(await soul.storage.triggers.list(T)) == 3 and len(await soul.storage.deployments.list(T)) == 1
    assert (await soul.storage.workflows.latest(T, "helpdesk-new-ticket")).version == 2


async def test_updating_changes_only_what_changed(soul):
    first = await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    polls = [t for t in await soul.storage.triggers.list(T) if t.kind == "poll"]
    for poll in polls:  # each poll already remembers what it saw
        poll.state = {"polled": True, "seen": ["x"]}
        await soul.storage.triggers.save(poll)
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")  # same answers: polls untouched
    assert all(
        t.state == {"polled": True, "seen": ["x"]} for t in await soul.storage.triggers.list(T) if t.kind == "poll"
    )
    moved = {**ANSWERS, "ticket_target": "acme/other"}
    again = await soul.deployer.deploy(T, "helpdesk", moved, {}, "admin")  # another project: polls start fresh
    assert [t.id for t in again.triggers] == [t.id for t in first.triggers]
    assert all(t.state == {} for t in await soul.storage.triggers.list(T) if t.kind == "poll")
    [record] = await soul.storage.deployments.list(T)
    assert record.settings["ticket_target"] == "acme/other"


async def test_a_new_ticket_makes_a_confidential_issue_and_confirms_by_email(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    body = {"name": "Dana", "email": "dana@example.test", "subject": "Printer broken", "message": "Blank pages."}
    run = await _run(soul, "helpdesk-new-ticket", {"body": body})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [issue] = soul.fake.gitlab("POST", "/issues")
    assert issue["labels"] == "Status::New" and issue["confidential"] is True
    assert issue["description"].startswith("Customer email: dana@example.test\n")
    [mail] = soul.fake.sent()
    assert mail["to"] == [{"email": "dana@example.test"}] and "T-7" in mail["subject"]
    assert mail["sender"] == {"name": "Acme Support", "email": "support@acme.test"}
    assert mail["replyTo"] == {"email": "support@acme.test"}


async def test_a_reply_comment_is_emailed_and_the_ticket_moves_on(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    soul.fake.notes = [
        {"id": 3, "body": "added Action::Reply label", "system": True},
        {"id": 2, "body": "Reply: Please try the new driver.\n\nThanks!", "system": False},
        {"id": 1, "body": "Reply: an older, answered reply", "system": False},
    ]
    run = await _run(soul, "helpdesk-replies", {"item": ISSUE})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [mail] = soul.fake.sent()
    assert mail["to"] == [{"email": "dana@example.test"}] and mail["subject"] == "Re: Printer broken (T-7)"
    assert mail["textContent"].startswith("Please try the new driver.") and "older" not in mail["textContent"]
    [change] = soul.fake.gitlab("PUT", "/issues/7")
    assert change == {"remove_labels": "Action::Reply", "add_labels": "Status::Waiting for customer"}
    assert soul.fake.gitlab("POST", "/notes")[0]["internal"] is True


async def test_no_reply_comment_means_nothing_is_sent_and_the_label_is_cleared(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    soul.fake.notes = [{"id": 1, "body": "just a thought", "system": False}]
    run = await _run(soul, "helpdesk-replies", {"item": ISSUE})
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert soul.fake.sent() == []
    assert soul.fake.gitlab("PUT", "/issues/7") == [{"remove_labels": "Action::Reply"}]
    assert "Nothing was sent" in soul.fake.gitlab("POST", "/notes")[0]["body"]


async def test_a_closed_ticket_is_announced_once(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    closed = {**ISSUE, "labels": ["Status::Waiting for customer"]}
    assert (await _run(soul, "helpdesk-closed", {"item": closed})).status is RunStatus.SUCCEEDED
    assert len(soul.fake.sent()) == 1 and soul.fake.sent()[0]["subject"].startswith("Your request is resolved")
    assert soul.fake.gitlab("PUT", "/issues/7") == [{"add_labels": "Status::Closed"}]
    again = {**ISSUE, "labels": ["Status::Closed"]}  # GitLab lists it again after the label change
    await _run(soul, "helpdesk-closed", {"item": again})
    assert len(soul.fake.sent()) == 1


async def test_the_form_and_the_checks_before_a_deploy(soul):
    form = await soul.deployer.form(T, "helpdesk")
    assert [s.key for s in form.settings] == [
        "ticket_target",
        "from_email",
        "from_name",
        "default_language",
        "second_language",
        "reply_to",
        "ai_route",
    ]
    second = next(s for s in form.settings if s.key == "second_language")
    assert [c.value for c in second.choices] == ["", "fr", "es", "de", "he", "it"] and second.required is False
    assert [(s.slot, len(s.connections)) for s in form.slots] == [("ticket_store", 1), ("mail_out", 1), ("mailbox", 0)]
    with pytest.raises(DeployError, match="needed"):
        await soul.deployer.deploy(T, "helpdesk", {**ANSWERS, "from_email": ""}, {}, "admin")
    with pytest.raises(DeployError, match="braces"):
        await soul.deployer.deploy(T, "helpdesk", {**ANSWERS, "from_name": "{{ secret.token }}"}, {}, "admin")
    await soul.connections.create(T, "gitlab", "Second", {"token": "glpat-y", "host": "gitlab.com"}, actor="admin")
    with pytest.raises(DeployError, match="choose which connection"):
        await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    wrong = {"ticket_store": (await soul.connections.list(T))[-1].id[::-1]}
    with pytest.raises(DeployError, match="can't fill"):
        await soul.deployer.deploy(T, "helpdesk", ANSWERS, wrong, "admin")


async def test_removing_a_deploy_takes_everything_away(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    assert await soul.deployer.remove(T, "helpdesk", "admin") is True
    assert await soul.storage.triggers.list(T) == [] and await soul.storage.deployments.list(T) == []
    assert await soul.deployer.remove(T, "helpdesk", "admin") is False


async def test_the_overview_reports_a_healthy_system_then_a_failing_one(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    [quiet] = await soul.systems.all(T)
    assert (quiet.template, quiet.health, quiet.reasons) == ("helpdesk", "ok", [])
    assert [(w.name, w.runs_24h) for w in quiet.workflows][0] == ("helpdesk-new-ticket", 0)
    body = {"name": "Dana", "email": "dana@example.test", "subject": "Printer broken", "message": "Blank pages."}
    await _run(soul, "helpdesk-new-ticket", {"body": body})
    [busy] = await soul.systems.all(T)
    assert busy.health == "ok" and busy.workflows[0].runs_24h == 1 and busy.workflows[0].last_status == "succeeded"
    assert [r.workflow for r in busy.recent_runs] == ["helpdesk-new-ticket"]
    assert [c.status for c in busy.connections] == ["active", "active"]


async def test_a_failed_run_or_a_lost_connection_shows_in_the_overview(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    soul.fake.notes = "not a list"  # nonsense from pretend GitLab: the reply fails
    await _run(soul, "helpdesk-replies", {"item": ISSUE})
    [system] = await soul.systems.all(T)
    assert system.health == "failing" and any("Send replies written in the ticket service" in r for r in system.reasons)
    assert system.recent_runs[0].status == "failed" and system.recent_runs[0].error
    [record] = await soul.storage.deployments.list(T)
    await soul.storage.connections.delete(T, record.resources["connections"]["mail_out"])
    [system] = await soul.systems.all(T)
    assert any(c.status == "deleted" for c in system.connections) and any("was removed" in r for r in system.reasons)


HEBREW_HELLO = "\u05e9\u05dc\u05d5\u05dd"  # shalom
HEBREW_RECEIVED = "\u05e7\u05d9\u05d1\u05dc\u05e0\u05d5"  # we received
HEBREW_REPLY = "\u05ea\u05e9\u05d5\u05d1\u05d4"  # reply


async def test_emails_follow_the_customers_language_and_the_organizations_wording(soul):
    await soul.deployer.deploy(T, "helpdesk", {**ANSWERS, "second_language": "he"}, {}, "admin")
    body = {"name": "Dana", "email": "dana@example.test", "subject": "Printer", "message": "Blank.", "language": "he"}
    assert (await _run(soul, "helpdesk-new-ticket", {"body": body})).status is RunStatus.SUCCEEDED
    [issue] = soul.fake.gitlab("POST", "/issues")
    assert "Customer language: he\n" in issue["description"]
    [mail] = soul.fake.sent()
    assert mail["subject"].startswith(HEBREW_RECEIVED) and mail["textContent"].startswith(HEBREW_HELLO)
    # replies stay in Hebrew: the ticket remembers its language
    item = {**ISSUE, "description": issue["description"]}
    soul.fake.notes = [{"id": 1, "body": "Reply: hi there", "system": False}]
    assert (await _run(soul, "helpdesk-replies", {"item": item})).status is RunStatus.SUCCEEDED
    assert soul.fake.sent()[-1]["subject"].startswith(HEBREW_REPLY)
    # own wording wins; unknown languages fall back to English
    await soul.mail.save(T, "helpdesk", "confirmation", "en", "Got it ({ticket})", "Hi {name}, we have it. {from_name}")
    body.update(language="xx")
    await _run(soul, "helpdesk-new-ticket", {"body": body})
    assert soul.fake.sent()[-1]["subject"] == "Got it (T-7)"
    assert soul.fake.sent()[-1]["textContent"] == "Hi Dana, we have it. Acme Support"


async def test_a_language_that_was_not_chosen_gets_the_main_language(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")  # English only: no second language
    body = {"name": "Dana", "email": "dana@example.test", "subject": "Printer", "message": "Blank.", "language": "he"}
    await _run(soul, "helpdesk-new-ticket", {"body": body})
    assert soul.fake.sent()[-1]["subject"] == "We received your request (T-7)"  # Hebrew ships but wasn't chosen
    french_german = {**ANSWERS, "default_language": "fr", "second_language": "de"}
    await soul.deployer.deploy(T, "helpdesk", french_german, {}, "admin")
    body.update(language="")  # no language: the main one (French)
    await _run(soul, "helpdesk-new-ticket", {"body": body})
    assert soul.fake.sent()[-1]["subject"].startswith("Nous avons bien re\u00e7u")
    body.update(language="de")
    await _run(soul, "helpdesk-new-ticket", {"body": body})
    assert soul.fake.sent()[-1]["subject"].startswith("Wir haben Ihre Anfrage erhalten")


async def test_the_language_questions_are_checked(soul):
    same = {**ANSWERS, "default_language": "fr", "second_language": "fr"}
    with pytest.raises(DeployError, match="must differ"):
        await soul.deployer.deploy(T, "helpdesk", same, {}, "admin")
    with pytest.raises(DeployError, match="choose one from the list"):
        await soul.deployer.deploy(T, "helpdesk", {**ANSWERS, "default_language": "xx"}, {}, "admin")


async def test_the_mail_step_is_written_for_the_service_that_was_chosen(soul):
    sendgrid = await soul.connections.create(T, "sendgrid", "SendGrid", {"token": "SG.x"}, actor="admin")
    with pytest.raises(DeployError, match="which connection"):  # Brevo and SendGrid fit: must choose
        await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {"mail_out": sendgrid.id}, "admin")
    steps = (await soul.storage.workflows.latest(T, "helpdesk-new-ticket")).definition["steps"]
    sent = next(s for s in steps if s["id"] == "send_confirmation")
    assert sent["use"] == "sendgrid.send_email_rich" and sent["connection"] == sendgrid.id
    assert sent["with"]["html"] == "{{ steps.write_confirmation.output.html }}"
    assert sent["with"]["from"] == "support@acme.test" and "from_email" not in sent["with"]
    assert not any("brevo" in str(s) for s in steps)


async def test_the_update_form_starts_from_the_connections_in_use(soul):
    await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    form = await soul.deployer.form(T, "helpdesk")
    used = {s.slot: s.current for s in form.slots if not s.opt_in}  # the optional mailbox is unused
    [record] = await soul.storage.deployments.list(T)
    assert used == record.resources["connections"] and all(used.values())


async def test_membership_says_which_system_owns_each_workflow_and_trigger(soul):
    from app.main import create_app
    from app.security import ApiToken

    done = await soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    await soul.workflows.save(
        T, "mine", {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://x.test"}}]}, "admin"
    )
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    admin = {"Authorization": f"Bearer {soul.settings.api_token}", "X-Soul-Tenant": T, "X-Soul-Role": "admin"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as client:
        found = (await client.get("/api/systems/membership", headers=admin)).json()
    assert set(found["workflows"]) == set(done.workflows) and "mine" not in found["workflows"]
    assert found["workflows"]["helpdesk-replies"] == {"template": "helpdesk", "title": "Customer Helpdesk"}
    assert set(found["triggers"]) == {t.id for t in done.triggers}
