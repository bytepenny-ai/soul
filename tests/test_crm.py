"""The sales pipeline (crm.yaml): deploy with Soul's store, a lead via webhook, the morning list, the pipeline
dashboard and buttons, with pretend mail."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.config import Settings
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.records import BUILTIN
from app.runtime import SoulRuntime
from app.usecases.deploy_service import DeployError
from tests.conftest import FAST_KDF, PASSPHRASE

T = "e" * 32
ANSWERS = {"from_email": "sales@acme.test", "from_name": "Acme Sales", "notify_email": "team@acme.test"}
LEAD = {
    "name": "Dana Levi",
    "email": "Dana@Example.test",
    "phone": "050",
    "company": "Levi Ltd",
    "message": "Need a quote.",
}


class Mail:
    """A pretend Brevo keeping what was sent."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(json.loads(request.content))
        return httpx.Response(201, json={"messageId": "<m@brevo>"})


@pytest.fixture
async def soul(storage, tmp_path):
    mail = Mail()
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="admin"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(mail.handle)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    await runtime.connections.create(T, "brevo", "Brevo", {"token": "xkeysib-x"}, actor="admin")
    await runtime.deployer.deploy(T, "crm", ANSWERS, {}, "admin")
    runtime.mail_box = mail
    yield runtime
    await runtime.http.aclose()


async def _run(soul, workflow: str, payload: dict):
    run = await soul.runs.start(T, workflow, payload, actor="admin")
    await soul.worker.drain()
    return (await soul.runs.get(T, run.id))[0]


async def _records(soul, table: str, **where) -> list[dict]:
    return (await soul.actions.get("record.find").run(_ctx(soul), {"table": table, "where": where, "limit": 500}))[
        "value"
    ]


def _ctx(soul):
    from app.engine.actions import ActionContext

    return ActionContext(T, "test", "step", BUILTIN, soul.broker)


async def test_the_deploy_uses_soul_own_store_and_makes_the_workflows_and_three_triggers(soul):
    [record] = await soul.storage.deployments.list(T)
    assert record.resources["connections"]["crm_store"] == BUILTIN
    assert len(record.resources["workflows"]) == 15
    assert sorted(t.kind for t in await soul.storage.triggers.list(T)) == ["schedule", "schedule", "webhook"]
    form = await soul.deployer.form(T, "crm")
    store = next(s for s in form.slots if s.slot == "crm_store")
    assert [c.id for c in store.connections] == [BUILTIN]  # nothing else keeps records yet
    with pytest.raises(DeployError, match="needed"):  # team email has no default
        await soul.deployer.deploy(T, "crm", {**ANSWERS, "notify_email": ""}, {}, "admin")


async def test_a_lead_becomes_a_contact_a_deal_and_a_note_and_two_emails(soul):
    run = await _run(soul, "crm-new-lead", {"body": LEAD})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [contact] = await _records(soul, "contacts")
    assert (contact["name"], contact["email"], contact["company"], contact["language"]) == (
        "Dana Levi",
        "dana@example.test",
        "Levi Ltd",
        "en",
    )
    [deal] = await _records(soul, "deals")
    assert (deal["stage"], deal["contact_id"], deal["company"], deal["title"]) == (
        "New",
        contact["id"],
        "Levi Ltd",
        "Levi Ltd",
    )
    due = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    assert deal["follow_up"] == due
    [note] = await _records(soul, "notes", deal_id=deal["id"])
    assert (note["kind"], note["text"]) == ("lead", "Need a quote.")
    sent = [m["to"][0]["email"] for m in soul.mail_box.sent]
    assert sorted(sent) == ["dana@example.test", "team@acme.test"] or sorted(sent) == [
        "Dana@Example.test",
        "team@acme.test",
    ]
    assert any("New lead: Dana Levi" in m["subject"] for m in soul.mail_box.sent)


async def test_the_same_person_twice_is_one_contact_with_two_deals(soul):
    await _run(soul, "crm-new-lead", {"body": LEAD})
    [won] = await _records(soul, "deals")
    await _run(soul, "crm-move-deal", {"id": won["id"], "stage": "Won"})  # an open deal would be joined
    await _run(
        soul,
        "crm-new-lead",
        {"body": {**LEAD, "email": "DANA@example.TEST", "subject": "Second order", "amount": "1,500"}},
    )
    assert len(await _records(soul, "contacts")) == 1
    deals = await _records(soul, "deals")
    assert sorted(d["title"] for d in deals) == ["Levi Ltd", "Second order"]
    assert sorted(d["amount"] for d in deals) == [0, 1500]


async def test_a_lead_added_by_hand_is_not_emailed_and_a_lead_without_email_still_works(soul):
    run = await _run(soul, "crm-new-lead", {"body": {"name": "Walk-in", "source": "manual", "quiet": "yes"}})
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert soul.mail_box.sent == []
    [deal] = await _records(soul, "deals")
    assert (deal["contact_name"], deal["title"], deal["source"]) == ("Walk-in", "Walk-in", "manual")


async def test_the_morning_list_names_the_deals_that_are_due_and_skips_the_rest(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes"}})
    [deal] = await _records(soul, "deals")
    run = await _run(soul, "crm-daily-digest", {})
    assert run.status is RunStatus.SUCCEEDED and soul.mail_box.sent == []  # follow-up is days ahead
    past = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    assert (
        await _run(soul, "crm-update-deal", {"id": deal["id"], "changes": {"follow_up": past}})
    ).status is RunStatus.SUCCEEDED
    assert (await _run(soul, "crm-daily-digest", {})).status is RunStatus.SUCCEEDED
    [digest] = soul.mail_box.sent
    assert digest["to"][0]["email"] == "team@acme.test" and "Follow-ups due: 1" in digest["subject"]
    assert "Levi Ltd" in digest["textContent"] and f"due {past}" in digest["textContent"]
    await _run(soul, "crm-move-deal", {"id": deal["id"], "stage": "Won"})  # a won deal is left out
    soul.mail_box.sent.clear()
    await _run(soul, "crm-daily-digest", {})
    assert soul.mail_box.sent == []


async def test_moving_a_deal_to_won_closes_it_and_writes_the_timeline(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes"}})
    [deal] = await _records(soul, "deals")
    assert (await _run(soul, "crm-move-deal", {"id": deal["id"], "stage": "Won"})).status is RunStatus.SUCCEEDED
    [won] = await _records(soul, "deals")
    assert won["stage"] == "Won" and won["closed_at"] == datetime.now(UTC).date().isoformat()
    await _run(soul, "crm-move-deal", {"id": deal["id"], "stage": "Proposal"})
    [again] = await _records(soul, "deals")
    assert again["stage"] == "Proposal" and again["closed_at"] == ""
    texts = [n["text"] for n in await _records(soul, "notes", deal_id=deal["id"], kind="stage")]
    assert sorted(texts) == ["Moved to Proposal", "Moved to Won"]


async def test_the_email_button_sends_to_the_contact_and_logs_it(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes"}})
    [deal] = await _records(soul, "deals")
    run = await _run(soul, "crm-send-email", {"id": deal["id"], "subject": "Your quote", "text": "It is attached."})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [mail] = soul.mail_box.sent
    assert (
        mail["subject"] == "Your quote"
        and "It is attached." in mail["textContent"]
        and "Hello Dana Levi" in mail["textContent"]
    )
    [note] = await _records(soul, "notes", deal_id=deal["id"], kind="email")
    assert note["text"] == "Email sent: Your quote"


async def test_the_ai_summary_says_so_when_no_route_is_chosen(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes"}})
    [deal] = await _records(soul, "deals")
    assert (await _run(soul, "crm-summarise", {"id": deal["id"]})).status is RunStatus.SUCCEEDED
    [note] = await _records(soul, "notes", deal_id=deal["id"], kind="ai")
    assert "No AI route is set" in note["text"]


async def test_the_dashboard_shows_the_pipeline_with_totals_and_a_timeline(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes", "amount": 1200}})
    await _run(soul, "crm-new-lead", {"body": {"name": "Omer", "email": "o@x.test", "quiet": "yes", "amount": 300}})
    [omer] = await _records(soul, "deals", contact_name="Omer")
    await _run(soul, "crm-move-deal", {"id": omer["id"], "stage": "Won"})
    board = await soul.dashboards.board(T, "crm")
    tiles = {t.title: (t.count, t.total) for t in board.tiles}
    assert tiles["New"] == (1, 1200.0) and tiles["Won"] == (1, 300.0) and tiles["Lost"] == (0, 0.0)
    levi = next(r for r in board.rows if r["contact"] == "Dana Levi")
    assert (levi["stage"], levi["amount"], levi["email"]) == ("New", "1200", "dana@example.test")
    detail = await soul.dashboards.detail(T, "crm", levi["id"])
    assert [h.text for h in detail.history] == ["Need a quote."] and detail.history[0].who == "website"
    keys = [a.key for a in board.actions]
    assert {"email", "stage", "note", "follow_up", "amount", "summary", "add_lead"} <= set(keys)
    stage = next(a for a in board.actions if a.key == "stage")
    assert stage.fields[0].type == "select" and stage.fields[0].choices == [
        "New",
        "Contacted",
        "Proposal",
        "Won",
        "Lost",
    ]
    run_id, workflow = await soul.dashboards.act(T, "crm", "stage", levi["id"], {"stage": "Contacted"}, "dana")
    assert workflow == "crm-move-deal"


async def test_deleting_a_lead_removes_its_deal_and_timeline_and_its_contact_when_it_has_no_other_deal(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes"}})
    [won] = await _records(soul, "deals")
    await _run(soul, "crm-move-deal", {"id": won["id"], "stage": "Won"})  # an open deal would be joined
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes", "subject": "Second"}})
    first, second = sorted(await _records(soul, "deals"), key=lambda d: d["created_at"] + d["title"])
    other = await _records(soul, "deals", title=second["title"])
    doomed = first if first["title"] != "Second" else second
    kept = second if doomed is first else first
    await _run(soul, "crm-add-note", {"id": doomed["id"], "text": "Called."})
    run = await _run(soul, "crm-delete-lead", {"id": doomed["id"]})
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert [d["id"] for d in await _records(soul, "deals")] == [kept["id"]]
    assert await _records(soul, "notes", deal_id=doomed["id"]) == []
    assert len(await _records(soul, "contacts")) == 1 and other  # the contact still has a deal
    assert (await _run(soul, "crm-delete-lead", {"id": kept["id"]})).status is RunStatus.SUCCEEDED
    assert await _records(soul, "deals") == [] and await _records(soul, "contacts") == []
    assert await _records(soul, "notes") == []


async def test_a_note_can_be_edited_or_deleted_but_the_rest_of_the_timeline_cannot(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes"}})
    [deal] = await _records(soul, "deals")
    await _run(soul, "crm-add-note", {"id": deal["id"], "text": "Call on Monday"})
    detail = await soul.dashboards.detail(T, "crm", deal["id"])
    notes = [h for h in detail.history if h.editable]
    assert [h.text for h in notes] == ["Call on Monday"] and len(detail.history) > 1  # the lead line isn't editable
    run_id, workflow = await soul.dashboards.change_line(T, "crm", deal["id"], notes[0].id, "Call on Tuesday", "dana")
    assert workflow == "crm-edit-note"
    await soul.worker.drain()
    assert [n["text"] for n in await _records(soul, "notes", kind="note")] == ["Call on Tuesday"]
    other = next(h for h in detail.history if not h.editable)
    with pytest.raises(LookupError):
        await soul.dashboards.change_line(T, "crm", deal["id"], other.id, None, "dana")
    await soul.dashboards.change_line(T, "crm", deal["id"], notes[0].id, None, "dana")
    await soul.worker.drain()
    assert await _records(soul, "notes", kind="note") == []
    assert await _records(soul, "notes", kind="lead")  # the lead line stays


async def test_the_email_has_an_html_part_with_the_written_marks_and_the_chosen_direction(soul):
    await _run(soul, "crm-new-lead", {"body": {**LEAD, "quiet": "yes"}})
    [deal] = await _records(soul, "deals")
    text = "Hello **Dana**\n\n- one\n- two"
    run = await _run(soul, "crm-send-email", {"id": deal["id"], "subject": "Quote", "text": text, "direction": "rtl"})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [mail] = soul.mail_box.sent
    assert "<strong>Dana</strong>" in mail["htmlContent"] and "<li>one</li>" in mail["htmlContent"]
    assert mail["htmlContent"].startswith('<div dir="rtl"') and "**" not in mail["textContent"]
