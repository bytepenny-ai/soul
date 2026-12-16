"""The Customer Helpdesk dashboard: rows and tiles from GitLab issues, ticket history and button workflows, with
pretend GitLab and Brevo."""

import re

import httpx
import pytest

from app.domain.runs import RunStatus
from app.usecases.deploy_service import DeployError
from tests.test_usecase_deploy import ANSWERS, T
from tests.test_usecase_deploy import soul as _soul  # noqa: F401  (the fixture)

DESCRIPTION = "Customer email: dana@example.test\nCustomer name: Dana\n\nIt prints blank pages."


def _issue(iid: int, labels: list[str], state: str = "opened", description: str = DESCRIPTION) -> dict:
    return {
        "iid": iid,
        "title": f"Ticket {iid}",
        "description": description,
        "labels": labels,
        "state": state,
        "updated_at": "2026-11-30T09:00:00Z",
        "web_url": f"https://gitlab.com/acme/helpdesk/-/issues/{iid}",
    }


ISSUES = [
    _issue(1, ["Status::New"]),
    _issue(2, ["Status::Waiting for customer"]),
    _issue(3, [], description="No email in this one"),
    _issue(4, ["Status::Waiting for customer", "Status::Closed"], state="closed"),
]


@pytest.fixture
async def soul(_soul):  # noqa: F811
    inner = _soul.fake.handle

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/issues"):
            _soul.fake.calls.append(request)
            return httpx.Response(200, json=ISSUES)
        one = re.search(r"/issues/(\d+)$", request.url.path)
        if request.method == "GET" and one:
            _soul.fake.calls.append(request)
            return httpx.Response(200, json=next(i for i in ISSUES if str(i["iid"]) == one.group(1)))
        return inner(request)

    _soul.http._transport = httpx.MockTransport(handle)
    await _soul.deployer.deploy(T, "helpdesk", ANSWERS, {}, "admin")
    return _soul


async def _wait(soul, run_id: str):
    await soul.worker.drain()
    return (await soul.runs.get(T, run_id))[0]


async def test_the_board_reads_rows_and_counts_the_tiles(soul):
    board = await soul.dashboards.board(T, "helpdesk")
    assert [c.key for c in board.columns] == [
        "id",
        "subject",
        "customer",
        "status",
        "updated",
        "link",
    ]  # description hidden
    by_id = {r["id"]: r for r in board.rows}
    assert by_id["1"]["status"] == "New" and by_id["1"]["customer"] == "dana@example.test"
    assert by_id["2"]["status"] == "Waiting for customer"
    assert by_id["3"]["status"] == "New" and by_id["3"]["customer"] == ""  # no label: new; no email: empty
    assert by_id["4"]["status"] == "Closed"  # closed issues are Closed whatever the labels
    assert {t.title: t.count for t in board.tiles} == {
        "Unanswered": 2, "In progress": 0, "Waiting for customer": 1, "Closed": 1,
    }  # fmt: skip
    assert board.statuses[0] == "New" and board.truncated is False
    assert [a.key for a in board.actions if not a.row_action] == ["test_ticket"]


async def test_a_ticket_shows_its_description_and_comments_without_gitlabs_own_lines(soul):
    soul.fake.notes = [
        {"id": 3, "body": "changed label", "system": True, "author": {"name": "GitLab"}, "created_at": "t3"},
        {"id": 2, "body": "Reply sent", "system": False, "author": {"name": "Alex"}, "created_at": "t2"},
    ]
    detail = await soul.dashboards.detail(T, "helpdesk", "1")
    assert detail.row["description"].startswith("Customer email:")
    assert [(h.who, h.text) for h in detail.history] == [("Alex", "Reply sent")]
    with pytest.raises(LookupError):
        await soul.dashboards.detail(T, "helpdesk", "999")


async def test_the_reply_button_emails_the_customer_and_moves_the_ticket(soul):
    run_id, workflow = await soul.dashboards.act(T, "helpdesk", "reply", "1", {"text": "Try the new driver."}, "dana")
    assert workflow == "helpdesk-reply-now"
    run = await _wait(soul, run_id)
    assert run.status is RunStatus.SUCCEEDED, run.error
    [mail] = soul.fake.sent()
    assert mail["textContent"].startswith("Try the new driver.") and mail["subject"].endswith("(T-1)")
    [change] = soul.fake.gitlab("PUT", "/issues/1")
    assert change["add_labels"] == "Status::Waiting for customer"


async def test_buttons_refuse_what_does_not_fit_the_ticket(soul):
    with pytest.raises(DeployError, match="isn't available"):
        await soul.dashboards.act(T, "helpdesk", "reply", "4", {"text": "x"}, "dana")  # closed
    with pytest.raises(DeployError, match="needs: customer"):
        await soul.dashboards.act(T, "helpdesk", "reply", "3", {"text": "x"}, "dana")  # no email known
    with pytest.raises(DeployError, match="Fill in"):
        await soul.dashboards.act(T, "helpdesk", "reply", "1", {"text": "  "}, "dana")
    with pytest.raises(DeployError, match="Choose a ticket"):
        await soul.dashboards.act(T, "helpdesk", "close", "", {}, "dana")
    with pytest.raises(LookupError):
        await soul.dashboards.act(T, "helpdesk", "nope", "1", {}, "dana")
    assert soul.fake.sent() == []


async def test_close_and_the_test_ticket_buttons_start_their_workflows(soul):
    run_id, _ = await soul.dashboards.act(T, "helpdesk", "close", "2", {}, "dana")
    assert (await _wait(soul, run_id)).status is RunStatus.SUCCEEDED
    assert soul.fake.gitlab("PUT", "/issues/2") == [{"state_event": "close"}]
    form = {"email": "dana@example.test", "subject": "Hello", "message": "Testing."}
    run_id, workflow = await soul.dashboards.act(T, "helpdesk", "test_ticket", "", form, "dana")
    assert workflow == "helpdesk-new-ticket" and (await _wait(soul, run_id)).status is RunStatus.SUCCEEDED
    [issue] = soul.fake.gitlab("POST", "/issues")
    assert issue["title"] == "Hello" and issue["description"].startswith("Customer email: dana@example.test")


async def test_a_system_that_is_not_deployed_has_no_dashboard(soul):
    await soul.deployer.remove(T, "helpdesk", "admin")
    with pytest.raises(DeployError, match="isn't deployed"):
        await soul.dashboards.board(T, "helpdesk")
    with pytest.raises(LookupError):
        await soul.dashboards.board(T, "vacation_rental")  # a template without a dashboard


async def test_an_internal_note_can_be_edited_or_deleted_but_a_reply_or_a_stranger_id_cannot(soul):
    soul.fake.notes = [
        {"id": 6, "body": "Public line", "internal": False, "system": False, "author": {"name": "Dana"}},
        {"id": 5, "body": "My note", "internal": True, "system": False, "author": {"name": "Alex"}},
    ]
    detail = await soul.dashboards.detail(T, "helpdesk", "1")
    assert {h.id: h.editable for h in detail.history} == {"6": False, "5": True}
    run_id, workflow = await soul.dashboards.change_line(T, "helpdesk", "1", "5", " New text ", "alex")
    run = await _wait(soul, run_id)
    assert workflow == "helpdesk-edit-note" and run.status is RunStatus.SUCCEEDED, run.error
    assert soul.fake.gitlab("PUT", "/notes/5") == [{"body": "New text"}]
    run_id, workflow = await soul.dashboards.change_line(T, "helpdesk", "1", "5", None, "alex")
    assert workflow == "helpdesk-delete-note" and (await _wait(soul, run_id)).status is RunStatus.SUCCEEDED
    assert [c.method for c in soul.fake.calls if c.url.path.endswith("/notes/5")] == ["PUT", "DELETE"]
    for line_id in ("6", "77"):  # a public line, and an id not in this ticket
        with pytest.raises(LookupError):
            await soul.dashboards.change_line(T, "helpdesk", "1", line_id, "x", "alex")
    with pytest.raises(DeployError, match="Write the note"):
        await soul.dashboards.change_line(T, "helpdesk", "1", "5", "  ", "alex")


async def test_the_reply_form_offers_the_helpdesk_languages_and_the_pick_beats_the_ticket(soul):
    await soul.deployer.deploy(
        T, "helpdesk", {**ANSWERS, "default_language": "he", "second_language": "fr"}, {}, "admin"
    )
    board = await soul.dashboards.board(T, "helpdesk")
    field = next(f for a in board.actions if a.key == "reply" for f in a.fields if f.name == "language")
    assert field.choices == ["", "he", "fr", "en"] and field.choice_labels["he"] == "Hebrew" and not field.required
    await soul.dashboards.act(T, "helpdesk", "reply", "1", {"text": "Hello", "language": ""}, "dana")
    await soul.dashboards.act(T, "helpdesk", "reply", "1", {"text": "Hello", "language": "en"}, "dana")
    await soul.worker.drain()
    subjects = [m["subject"] for m in soul.fake.sent()]
    assert subjects[0].startswith("\u05ea\u05e9\u05d5\u05d1\u05d4:") and subjects[1].startswith("Re:")  # he, then en


async def test_a_history_line_has_its_time_so_the_panel_does_not_show_a_bare_dot(soul):
    soul.fake.notes = [
        {"id": 1, "body": "x", "internal": True, "system": False, "author": {"name": "Alex"}, "created_at": "t1"}
    ]
    detail = await soul.dashboards.detail(T, "helpdesk", "1")
    assert detail.history[0].when == "t1"


async def test_a_new_webhook_address_replaces_the_old_one(soul):
    [old] = [t for t in await soul.storage.triggers.list(T) if t.kind == "webhook"]
    path = await soul.deployer.new_webhook(T, "helpdesk", "admin")
    assert path.startswith(f"/hooks/{old.id}/") and len(path.split("/")[-1]) > 20
    token = path.split("/")[-1]
    run = await soul.triggers.receive_webhook(
        old.id, token, {"name": "A", "email": "a@x.test", "subject": "s", "message": "m"}
    )
    assert run.input["email"] == "a@x.test"
    from app.services.trigger_service import TriggerNotFound

    with pytest.raises(TriggerNotFound):
        await soul.triggers.receive_webhook(old.id, "an-old-or-wrong-token", {})
    await soul.deployer.remove(T, "helpdesk", "admin")
    with pytest.raises(DeployError, match="isn't deployed"):
        await soul.deployer.new_webhook(T, "helpdesk", "admin")
