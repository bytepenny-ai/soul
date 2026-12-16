"""The helpdesk's ticket services (app/tickets, ticket_actions.py): label names, driver shapes, and the whole helpdesk
(deploy, new ticket, reply) against pretend Zendesk, GitHub and Jira."""

import json
from typing import Any

import httpx
import pytest

from app.config import Settings
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.engine.actions import ActionError
from app.runtime import SoulRuntime
from app.tickets.github import GithubTickets
from app.tickets.gitlab import GitlabTickets
from app.tickets.jira import JiraTickets
from app.tickets.labels import KNOWN, LabelNames
from app.tickets.zendesk import ZendeskTickets
from tests.conftest import FAST_KDF, PASSPHRASE

T = "a" * 32


def test_labels_are_written_for_services_without_spaces_and_read_back():
    for label in KNOWN:
        for lower in (False, True):
            written = LabelNames.encode(label, lower)
            assert " " not in written and LabelNames.decode(written, lower) == label
    assert LabelNames.encode("Status::In progress", lower=True) == "status__in_progress"
    assert LabelNames.decode("billing") == "billing"  # unknown names pass as they are
    assert LabelNames.split("a, b,,c") == ["a", "b", "c"] and LabelNames.split(["x", " "]) == ["x"]


class Calls:
    """A pretend connector: records actions, answers what the test set for them."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers, self.made = answers, []

    async def __call__(self, name: str, fields: dict[str, Any]) -> Any:
        self.made.append((name, fields))
        return self.answers.get(name)


async def test_gitlab_answers_in_the_shared_shapes():
    calls = Calls(
        {
            "create_issue": {"iid": 7, "web_url": "https://gl/7"},
            "list_notes": [{"id": 1, "body": "Reply: hi", "system": False, "internal": True, "author": {"name": "Al"}}],
            "update_issue": {"state": "closed", "labels": ["a"]},
        }
    )
    driver = GitlabTickets(calls)
    made = await driver.create("g/p", "Hi", "text", ["Status::New"], True, "x@y.test")
    assert (made["id"], made["state"], made["labels"], made["url"]) == (7, "opened", ["Status::New"], "https://gl/7")
    assert calls.made[0][1]["labels"] == "Status::New" and calls.made[0][1]["confidential"] is True
    [note] = await driver.comments("g/p", "7", 5)
    assert (note["body"], note["internal"], note["system"], note["author"]) == ("Reply: hi", True, False, "Al")
    await driver.change("g/p", 7, ["A"], ["B", "C"], "close")
    assert calls.made[-1][1]["changes"] == {"add_labels": "A", "remove_labels": "B,C", "state_event": "close"}


async def test_zendesk_uses_tags_without_spaces_and_internal_notes():
    calls = Calls(
        {
            "create_ticket": {"id": 55},
            "search": [
                {"id": 55, "subject": "S", "description": "D", "status": "solved", "tags": ["status__closed", "x"]}
            ],
            "list_comments": [{"id": 1, "body": "b", "public": False, "author_id": 9}],
        }
    )
    driver = ZendeskTickets(calls)
    with pytest.raises(ActionError, match="email"):
        await driver.create("", "Hi", "t", [], True, "")
    await driver.create("", "Hi", "t", ["Status::New"], True, "dana@example.test")
    assert calls.made[0][1] == {
        "subject": "Hi", "text": "t", "requester_email": "dana@example.test", "tags": ["status__new"], "public": False,
    }  # fmt: skip
    [found] = await driver.find("", "closed", ["Action::Reply"], 10)
    assert (found["state"], found["labels"]) == ("closed", ["Status::Closed", "x"])
    assert calls.made[-1][1]["query"] == "status>hold tags:action__reply"
    [note] = await driver.comments("", 55, 5)
    assert note["internal"] is True
    await driver.change("", 55, ["Status::Waiting for customer"], ["Action::Reply"], "close")
    assert calls.made[-1][1]["changes"] == {
        "additional_tags": ["status__waiting_for_customer"], "remove_tags": ["action__reply"], "status": "solved",
    }  # fmt: skip


async def test_github_keeps_labels_as_written_and_computes_the_whole_list_on_a_change():
    calls = Calls(
        {
            "get_issue": {"number": 3, "labels": [{"name": "Action::Reply"}, {"name": "Status::New"}]},
            "list_comments": [{"id": 1, "body": "old"}, {"id": 2, "body": "new", "user": {"login": "agent"}}],
        }
    )
    driver = GithubTickets(calls)
    [first, second] = await driver.comments("a/b", 3, 5)
    assert (first["body"], first["author"], second["body"]) == ("new", "agent", "old")  # newest first
    await driver.change("a/b", 3, ["Status::Waiting for customer"], ["Action::Reply"], "")
    assert calls.made[-1][1]["changes"] == {"labels": ["Status::New", "Status::Waiting for customer"]}
    await driver.change("a/b", 3, [], [], "reopen")
    assert calls.made[-1][1]["changes"] == {"state": "open"}


async def test_jira_reads_rich_text_and_moves_an_issue_to_a_done_or_open_status():
    adf = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Reply: ok"}]}]}
    issue = {
        "key": "SUP-3", "self": "https://acme.atlassian.net/rest/api/3/issue/1",
        "fields": {
            "summary": "S", "description": adf, "labels": ["Status__New"],
            "status": {"statusCategory": {"key": "done"}},
        },
    }  # fmt: skip
    calls = Calls(
        {
            "get_issue": issue,
            "search": [],
            "list_comments": [{"id": "1", "body": adf, "jsdPublic": False, "author": {"displayName": "Al"}}],
            "list_transitions": [
                {"id": "11", "to": {"statusCategory": {"key": "indeterminate"}}},
                {"id": "21", "to": {"statusCategory": {"key": "done"}}},
                {"id": "31", "to": {"statusCategory": {"key": "new"}}},
            ],
        }
    )
    driver = JiraTickets(calls)
    got = await driver.get("SUP", "SUP-3")
    assert (got["description"], got["state"], got["labels"], got["url"]) == (
        "Reply: ok", "closed", ["Status::New"], "https://acme.atlassian.net/browse/SUP-3",
    )  # fmt: skip
    [note] = await driver.comments("SUP", "SUP-3", 5)
    assert (note["body"], note["internal"]) == ("Reply: ok", True)
    await driver.change("SUP", "SUP-3", ["Action::Reply"], [], "close")
    assert calls.made[-3][1]["changes"] == {"update": {"labels": [{"add": "Action__Reply"}]}}
    assert calls.made[-1] == ("transition_issue", {"key": "SUP-3", "transition_id": "21"})
    await driver.change("SUP", "SUP-3", [], [], "reopen")
    assert calls.made[-1][1]["transition_id"] == "31"  # To Do before In Progress
    await driver.find("SUP", "opened", ["Action::Reply"], 5)
    assert (
        calls.made[-1][1]["jql"]
        == 'project = "SUP" AND statusCategory != Done AND labels = "Action__Reply" ORDER BY updated DESC'
    )


async def test_jira_without_a_way_to_close_says_so():
    driver = JiraTickets(Calls({"list_transitions": [{"id": "1", "to": {"statusCategory": {"key": "new"}}}]}))
    with pytest.raises(ActionError, match="no status to close"):
        await driver.change("SUP", "SUP-3", [], [], "close")


ADF_REPLY = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Reply: hello"}]}]}


class FakeDesks:
    """Pretend Zendesk, GitHub, Jira and Brevo servers, recording every request."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        host, path, method = request.url.host, request.url.path, request.method
        if host == "api.brevo.com":
            return httpx.Response(201, json={"messageId": "<m@brevo>"})
        if host == "acme.zendesk.com":
            if path.endswith("/comments.json"):
                return httpx.Response(200, json={"comments": [{"id": 1, "body": "Reply: hello", "public": False}]})
            return httpx.Response(201 if method == "POST" else 200, json={"ticket": {"id": 55, "status": "new"}})
        if host == "api.github.com":
            if path.endswith("/comments"):
                answer = (
                    [{"id": 1, "body": "Reply: hello", "user": {"login": "agent"}}] if method == "GET" else {"id": 2}
                )
                return httpx.Response(200 if method == "GET" else 201, json=answer)
            if method == "POST":
                return httpx.Response(
                    201, json={"number": 12, "html_url": "https://github.com/acme/helpdesk/issues/12"}
                )
            return httpx.Response(200, json={"state": "open", "labels": [{"name": "Action::Reply"}]})
        if host == "acme.atlassian.net":
            if path.endswith("/comment") and method == "GET":
                return httpx.Response(200, json={"comments": [{"id": "1", "body": ADF_REPLY, "jsdPublic": False}]})
            if method == "POST" and path.endswith("/issue"):
                return httpx.Response(201, json={"key": "SUP-3", "id": "1"})
            return httpx.Response(201 if method == "POST" else 204, json={"id": "5"} if method == "POST" else None)
        return httpx.Response(404)

    def to(self, host: str, method: str, ending: str = "") -> list[dict]:
        return [
            json.loads(c.content or b"{}")
            for c in self.calls
            if c.url.host == host and c.method == method and c.url.path.endswith(ending)
        ]


SERVICES = {
    "zendesk": ({"username": "a@acme.test/token", "password": "tok", "subdomain": "acme"}, "acme.zendesk.com", ""),
    "github": ({"token": "github_pat_x"}, "api.github.com", "acme/helpdesk"),
    "jira": ({"username": "a@acme.test", "password": "tok", "site": "acme"}, "acme.atlassian.net", "SUP"),
}
ITEMS = {  # a ticket as the poll gives it
    "zendesk": {"id": 55, "title": "Printer", "labels": ["Action::Reply"]},
    "github": {"id": 12, "title": "Printer", "labels": ["Action::Reply"]},
    "jira": {"id": "SUP-3", "title": "Printer", "labels": ["Action::Reply"]},
}
CUSTOMER = "Customer email: dana@example.test\nCustomer name: Dana\n\nIt prints blank pages."


@pytest.fixture(params=sorted(SERVICES))
async def desk(request, storage, tmp_path):
    fake = FakeDesks()
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)),
        kdf=FAST_KDF,
    )
    secret, host, target = SERVICES[request.param]
    await storage.tenants.ensure(Tenant("Default", id=T))
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    await soul.connections.create(T, request.param, request.param.title(), secret, actor="admin")
    await soul.connections.create(T, "brevo", "Brevo", {"token": "xkeysib-x"}, actor="admin")
    answers = {"ticket_target": target, "from_email": "support@acme.test", "from_name": "Acme Support"}
    await soul.deployer.deploy(T, "helpdesk", answers, {}, "admin")
    soul.fake, soul.service, soul.host, soul.target = fake, request.param, host, target
    yield soul
    await soul.http.aclose()


async def _run(soul, workflow: str, payload: dict):
    run = await soul.runs.start(T, workflow, payload, actor="admin")
    await soul.worker.drain()
    return (await soul.runs.get(T, run.id))[0]


async def test_a_new_ticket_is_made_in_the_chosen_service_and_the_customer_is_emailed(desk):
    body = {"name": "Dana", "email": "dana@example.test", "subject": "Printer", "message": "Blank pages."}
    run = await _run(desk, "helpdesk-new-ticket", {"body": body})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [mail] = desk.fake.to("api.brevo.com", "POST")
    assert "dana@example.test" in json.dumps(mail)
    made = desk.fake.to(
        desk.host, "POST", {"zendesk": "tickets.json", "github": "issues", "jira": "issue"}[desk.service]
    )
    [request] = made
    assert "Customer email: dana@example.test" in json.dumps(request)  # the first line read back
    if desk.service == "zendesk":
        ticket = request["ticket"]
        assert ticket["requester"] == {"email": "dana@example.test"} and ticket["tags"] == ["status__new"]
        assert ticket["comment"]["public"] is False  # Zendesk mustn't email the customer: Soul does
    if desk.service == "github":
        assert request["labels"] == ["Status::New"]
    if desk.service == "jira":
        assert request["fields"]["labels"] == ["Status__New"] and request["fields"]["project"] == {"key": "SUP"}


async def test_a_reply_comment_is_emailed_noted_and_the_labels_move(desk):
    item = {**ITEMS[desk.service], "description": CUSTOMER}
    run = await _run(desk, "helpdesk-replies", {"item": item})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [mail] = desk.fake.to("api.brevo.com", "POST")
    assert "hello" in json.dumps(mail) and "dana@example.test" in json.dumps(mail)
    changes = [c for c in desk.fake.calls if c.url.host == desk.host and c.method in ("PUT", "PATCH")]
    sent = " ".join(c.content.decode() for c in changes)
    wrote = {
        "zendesk": "status__waiting_for_customer",
        "github": "Status::Waiting for customer",
        "jira": "Status__Waiting_for_customer",
    }
    assert wrote[desk.service] in sent  # the new status label went on


async def test_a_label_to_add_and_remove_at_once_is_only_added():
    from app.engine.ticket_actions import TicketChange

    class Driver:
        async def change(self, target, id, add, remove, event):
            self.seen = (add, remove)
            return {}

    driver = Driver()
    changes = {"add_labels": "Status::New", "remove_labels": "Status::New,Status::In progress"}
    await TicketChange(None, None)._do(driver, "t", {"id": "1", "changes": changes})
    assert driver.seen == (["Status::New"], ["Status::In progress"])
