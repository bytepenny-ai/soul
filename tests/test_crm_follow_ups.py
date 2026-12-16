"""CRM follow-ups and do-not-contact: sequences send days apart and stop at their limit, do-not-contact gets nothing,
and a STOP reply marks the contact."""

from datetime import UTC, datetime, timedelta

from app.domain.runs import RunStatus
from tests.test_crm import LEAD, T, _records, _run, soul  # noqa: F401 (soul is a fixture)


async def _deal(soul) -> dict:  # noqa: F811
    await _run(soul, "crm-new-lead", {"body": LEAD})
    [deal] = await _records(soul, "deals")
    return deal


async def _due_now(soul, deal_id: str) -> None:  # noqa: F811
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    await _run(soul, "crm-update-deal", {"id": deal_id, "changes": {"sequence_next": yesterday}})


async def test_follow_ups_go_out_in_order_and_stop_at_the_limit(soul):  # noqa: F811
    deal = await _deal(soul)
    soul.mail_box.sent.clear()
    started = await _run(soul, "crm-start-follow-ups", {"id": deal["id"]})
    assert started.status is RunStatus.SUCCEEDED, started.error
    [deal] = await _records(soul, "deals")
    assert deal["sequence_step"] == 0 and deal["sequence_next"] > datetime.now(UTC).date().isoformat()
    for number in (1, 2):
        await _due_now(soul, deal["id"])
        run = await _run(soul, "crm-follow-ups", {})
        assert run.status is RunStatus.SUCCEEDED, run.error
        await soul.worker.drain()
        [deal] = await _records(soul, "deals")
        assert deal["sequence_step"] == number
    subjects = [m["subject"] for m in soul.mail_box.sent]
    assert subjects == ["Following up: Levi Ltd", "Any thoughts? Levi Ltd"]
    assert "reply STOP" in soul.mail_box.sent[0]["textContent"]
    await _due_now(soul, deal["id"])
    await _run(soul, "crm-follow-ups", {})  # default limit: two
    await soul.worker.drain()
    assert len(soul.mail_box.sent) == 2


async def test_a_contact_marked_do_not_contact_gets_no_email(soul):  # noqa: F811
    deal = await _deal(soul)
    soul.mail_box.sent.clear()
    await _run(soul, "crm-start-follow-ups", {"id": deal["id"]})
    marked = await _run(soul, "crm-do-not-contact", {"id": deal["id"], "status": "do_not_contact"})
    assert marked.status is RunStatus.SUCCEEDED, marked.error
    [contact] = await _records(soul, "contacts")
    [deal] = await _records(soul, "deals")
    assert contact["status"] == "do_not_contact" and deal["sequence_next"] == ""
    sent = await _run(soul, "crm-send-email", {"id": deal["id"], "subject": "Hi", "text": "Hello"})
    assert sent.status is RunStatus.SUCCEEDED, sent.error
    assert soul.mail_box.sent == []
    notes = await _records(soul, "notes", deal_id=deal["id"], kind="email")
    assert [n["text"] for n in notes] == ["Not sent: this contact asked not to be emailed."]
