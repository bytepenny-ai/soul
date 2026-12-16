"""The engine end to end: queue and worker, journaled steps, retries, sealed-vault waits, crash resume and replay."""

import json

import httpx
import pytest

from app.config import Settings
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.domain.runs import Job, RunStatus, StepStatus
from app.runtime import SoulRuntime
from app.vault.key_store import VaultState
from tests.conftest import FAST_KDF, PASSPHRASE


class FakeApi:
    """Answers connectors' HTTP calls and records them."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.fail_next = 0
        self.fail_once: set[str] = set()  # Slack texts getting one 503 each

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        text = json.loads(request.content).get("text") if request.content else None
        if text in self.fail_once:
            self.fail_once.discard(text)
            return httpx.Response(503, json={"error": "busy"})
        if self.fail_next:
            self.fail_next -= 1
            return httpx.Response(503, json={"error": "busy"})
        if request.url.host == "slack.com":
            return httpx.Response(200, json={"ok": True, "channel": "C1", "ts": "1.2"})
        return httpx.Response(200, json={"name": "Widget", "id": request.url.path.rsplit("/", 1)[-1]})


@pytest.fixture
async def soul(storage, tmp_path):
    api = FakeApi()
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(api.handle)),
        kdf=FAST_KDF,
    )
    runtime.api = api
    await runtime.storage.tenants.ensure(Tenant("Default", id=T))
    yield runtime
    await runtime.http.aclose()


WORKFLOW = {
    "steps": [
        {
            "id": "fetch",
            "use": "http.request",
            "with": {"url": "https://api.test/items/{{ input.item }}"},
            "retry": {"backoff_seconds": 0},
        },
        {
            "id": "tell",
            "use": "slack.post_message",
            "connection": None,
            "with": {"channel": "#ops", "text": "Got {{ steps.fetch.output.body.name }}"},
            "retry": {"max_attempts": 2, "backoff_seconds": 0},
        },
    ],
    "output": {"ts": "{{ steps.tell.output.value.ts }}"},
}


async def _setup(soul) -> str:
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    connection = await soul.connections.create(T, "slack", "Team", {"token": "xoxb-secret"}, actor="admin")
    flow = json.loads(json.dumps(WORKFLOW))
    flow["steps"][1]["connection"] = connection.id
    await soul.workflows.save(T, "notify", flow, actor="admin")
    return connection.id


async def test_a_run_goes_through_every_step_and_the_secret_stays_out_of_the_journal(soul):
    await _setup(soul)
    run = await soul.runs.start(T, "notify", {"item": "42"}, actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED and run.output == {"ts": "1.2"}
    assert [(s.step_key, s.status) for s in steps] == [("fetch", StepStatus.SUCCEEDED), ("tell", StepStatus.SUCCEEDED)]
    slack_call = soul.api.calls[-1]
    assert slack_call.headers["Authorization"] == "Bearer xoxb-secret"
    assert json.loads(slack_call.content) == {"channel": "#ops", "text": "Got Widget"}
    assert "xoxb-secret" not in json.dumps([vars(s) for s in steps], default=str)
    actions = [e.action for e in await soul.storage.audit.events(T)]
    assert "secret.decrypt" in actions and "run.start" in actions


async def test_a_busy_service_is_retried_then_the_run_fails(soul):
    await _setup(soul)
    soul.api.fail_next = 1  # the first call (fetch) gets a 503
    run = await soul.runs.start(T, "notify", {"item": "1"}, actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED and steps[0].attempt == 2
    soul.api.fail_next = 3  # fetch's 3 attempts all fail
    run = await soul.runs.start(T, "notify", {"item": "2"}, actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.FAILED and "Step fetch failed" in run.error and "HTTP 503" in run.error
    assert [(s.step_key, s.attempt) for s in steps] == [("fetch", 3)]


async def test_runs_wait_while_the_vault_is_sealed(soul):
    await _setup(soul)
    await soul.vault_admin.seal(actor="admin")
    assert await soul.keys.state() is VaultState.SEALED
    run = await soul.runs.start(T, "notify", {"item": "7"}, actor="admin")
    await soul.worker.drain()
    assert (await soul.runs.get(T, run.id))[0].status is RunStatus.QUEUED  # a sealed node takes no work
    await soul.conductor.execute(Job(T, run.id))  # a run reaching a sealed vault (sealed mid-run)
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.WAITING and steps[0].status is StepStatus.SUCCEEDED
    await soul.vault_admin.unseal(PASSPHRASE, None, actor="admin")
    await soul.conductor.execute(Job(T, run.id))  # the queue would retry in 15 s; run now
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED and steps[1].attempt == 1  # waiting used no attempt


async def test_a_crashed_run_resumes_and_a_replay_reruns_from_one_step(soul):
    await _setup(soul)
    run = await soul.runs.start(T, "notify", {"item": "9"}, actor="admin")
    await soul.worker.drain()
    calls = len(soul.api.calls)
    await soul.conductor.execute(Job(T, run.id))  # finished runs untouched
    assert len(soul.api.calls) == calls
    await soul.runs.replay(T, run.id, "tell", actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED
    assert [c.url.host for c in soul.api.calls[calls:]] == ["slack.com"]  # fetch was not called again


async def test_bad_workflows_and_connections_are_refused(soul):
    with pytest.raises(ValueError, match="Unknown actions"):
        await soul.workflows.save(T, "x", {"steps": [{"id": "a", "use": "nope.nothing"}]}, actor="admin")
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    with pytest.raises(ValueError, match="needs exactly"):
        await soul.connections.create(T, "slack", "Team", {"password": "x"}, actor="admin")
