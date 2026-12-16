"""Branches and merges (graph.py, run_conductor.py): parallel branches, merges waiting, waiting or failing branches
not holding others, replays inside one branch, `when_not`, `merge`, `branches.at_once` and save checks."""

import time

import pytest

from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import RunStatus, StepStatus
from app.engine.actions import Action, ActionError, ActionWaiting
from tests.test_engine import soul  # noqa: F401  (the fixture)


class Slow(Action):
    """Sleeps `seconds`, returns `value`; records each call."""

    key = "test.slow"

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def run(self, context, params):
        import asyncio

        self.calls.append(context.step_key)
        await asyncio.sleep(params.get("seconds", 0))
        return {"value": params.get("value")}


class Flaky(Action):
    """Fails (retryable) `fails` times per step, then works; -1 never works."""

    key = "test.flaky"

    def __init__(self) -> None:
        self.tries: dict[str, int] = {}

    async def run(self, context, params):
        self.tries[context.step_key] = self.tries.get(context.step_key, 0) + 1
        if params["fails"] < 0 or self.tries[context.step_key] <= params["fails"]:
            raise ActionError("busy", retryable=True)
        return {"value": "ok"}


class Approve(Action):
    """Waits for a person the first time, then goes on."""

    key = "test.approve"

    def __init__(self) -> None:
        self.asked = 0

    async def run(self, context, params):
        self.asked += 1
        if self.asked == 1:
            raise ActionWaiting("waiting for an approval")
        return {"value": "approved"}


@pytest.fixture
def fakes(soul):  # noqa: F811
    actions = {"slow": Slow(), "flaky": Flaky(), "approve": Approve()}
    for action in actions.values():
        soul.actions.add(action)
    return actions


def slow(step_id: str, value: str, seconds: float = 0, **more) -> dict:
    return {"id": step_id, "use": "test.slow", "with": {"value": value, "seconds": seconds}, **more}


async def _run(soul, steps: list[dict], output=None):  # noqa: F811
    definition = {"steps": steps, **({"output": output} if output is not None else {})}
    await soul.workflows.save(T, "flow", definition, actor="admin")
    run = await soul.runs.start(T, "flow", {}, actor="admin")
    await soul.worker.drain()
    return await soul.runs.get(T, run.id)


async def test_branches_run_at_the_same_time_and_a_merge_reads_both(soul, fakes):  # noqa: F811
    started = time.monotonic()
    run, steps = await _run(
        soul,
        [
            slow("page", "text"),
            slow("translate", "fr", 0.4, after=["page"]),
            slow("links", "3 links", 0.4, after=["page"]),
            slow(
                "report",
                "{{ steps.translate.output.value }} + {{ steps.links.output.value }}",
                after=["translate", "links"],
            ),
        ],
    )
    assert run.status is RunStatus.SUCCEEDED and run.output == {"value": "fr + 3 links"}
    assert time.monotonic() - started < 0.75  # two 0.4 s branches in parallel
    assert [s.step_key for s in steps if s.status is StepStatus.SUCCEEDED] == ["page", "translate", "links", "report"]


async def test_two_branches_ending_the_workflow_give_both_results(soul, fakes):  # noqa: F811
    run, _ = await _run(soul, [slow("page", "p"), slow("a", "A", after=["page"]), slow("b", "B", after=["page"])])
    assert run.output == {"a": {"value": "A"}, "b": {"value": "B"}}


async def test_old_workflows_still_run_one_step_after_another(soul, fakes):  # noqa: F811
    run, _ = await _run(soul, [slow("one", "1", 0.1), slow("two", "{{ steps.one.output.value }}2", 0.1)])
    assert run.output == {"value": "12"}


async def test_a_waiting_branch_does_not_hold_up_the_other(soul, fakes):  # noqa: F811
    run, _ = await _run(
        soul,
        [
            slow("page", "p"),
            {"id": "ask", "use": "test.approve", "after": ["page"]},
            slow("post", "sent", after=["page"]),
            slow("done", "{{ steps.ask.output.value }}", after=["ask", "post"]),
        ],
    )
    assert run.status is RunStatus.WAITING and "approval" in run.error
    _, steps = await soul.runs.get(T, run.id)
    assert {s.step_key: s.status for s in steps}["post"] is StepStatus.SUCCEEDED  # the other branch went on
    await soul.storage.queue.wake(run.id)
    await soul.worker.drain()
    run, _ = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED and run.output == {"value": "approved"}
    assert fakes["slow"].calls.count("post") == 1  # the finished branch isn't rerun


async def test_a_failing_branch_step_is_retried_then_fails_after_the_other_branch(soul, fakes):  # noqa: F811
    branches = {"retry_every_seconds": 0, "max_retries": 2}
    run, steps = await _run(
        soul,
        [
            slow("page", "p", branches=branches),
            {"id": "bad", "use": "test.flaky", "after": ["page"], "with": {"fails": -1}},
            slow("good", "fine", 0.1, after=["page"]),
        ],
    )
    assert run.status is RunStatus.FAILED and "Step bad failed: busy" in run.error
    assert fakes["flaky"].tries["bad"] == 3  # first try and 2 retries
    assert {s.step_key: s.status for s in steps}["good"] is StepStatus.SUCCEEDED


async def test_a_replay_inside_one_branch_leaves_the_other_alone(soul, fakes):  # noqa: F811
    run, _ = await _run(
        soul,
        [
            slow("page", "p"),
            slow("a", "A", after=["page"]),
            slow("a2", "A2", after=["a"]),
            slow("b", "B", after=["page"]),
        ],
    )
    await soul.runs.replay(T, run.id, "a", actor="admin")
    await soul.worker.drain()
    assert (await soul.runs.get(T, run.id))[0].status is RunStatus.SUCCEEDED
    assert [fakes["slow"].calls.count(key) for key in ("page", "a", "a2", "b")] == [1, 2, 2, 1]


async def test_skip_branch_skips_the_rest_of_it_and_the_merge_still_runs(soul, fakes):  # noqa: F811
    never = {"value": "{{ steps.page.output.value }}", "op": "equals", "to": "nope"}
    run, steps = await _run(
        soul,
        [
            slow("page", "p"),
            slow("alert", "!", after=["page"], when=never, when_not="skip_branch"),
            slow("alert_more", "!!", after=["alert"]),
            slow("note", "n", after=["page"], when=never),  # when_not: continue (default)
            slow("note_more", "nn", after=["note"]),
            slow("merge", "m", after=["alert_more", "note_more"]),
        ],
    )
    status = {s.step_key: s.status for s in steps}
    assert run.status is RunStatus.SUCCEEDED
    assert status["alert"] is status["alert_more"] is status["note"] is StepStatus.SKIPPED
    assert status["note_more"] is status["merge"] is StepStatus.SUCCEEDED


async def test_merge_first_goes_on_with_the_first_branch(soul, fakes):  # noqa: F811
    started = time.monotonic()
    run, steps = await _run(
        soul,
        [
            slow("page", "p"),
            slow("fast", "F", after=["page"]),
            slow("slow_one", "S", 0.5, after=["page"]),
            slow("pick", "{{ steps.fast.output.value }}", after=["fast", "slow_one"], merge="first"),
        ],
        output={"pick": "{{ steps.pick.output.value }}"},
    )
    assert run.status is RunStatus.SUCCEEDED and run.output == {"pick": "F"}
    finished = {s.step_key: s.finished_at for s in steps}
    assert finished["pick"] < finished["slow_one"]  # didn't wait for the slow branch, which finished
    assert time.monotonic() - started >= 0.5


async def test_at_once_1_runs_the_branches_one_at_a_time(soul, fakes):  # noqa: F811
    started = time.monotonic()
    await _run(
        soul,
        [
            slow("page", "p", branches={"at_once": 1}),
            slow("a", "A", 0.3, after=["page"]),
            slow("b", "B", 0.3, after=["page"]),
        ],
    )
    assert time.monotonic() - started >= 0.6


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ([slow("a", "A", after=["ghost"])], "ghost, which doesn't exist"),
        ([slow("a", "A", after=["b"]), slow("b", "B")], "comes after it in the list"),
        ([slow("a", "A", after=["a"])], "can't run after itself"),
        (
            [
                slow("page", "p"),
                slow("x", "X", after=["page"]),
                slow("y", "{{ steps.x.output.value }}", after=["page"]),
            ],
            "branch beside it: x",
        ),
    ],
)
async def test_saving_refuses_bad_branches(soul, fakes, steps, message):  # noqa: F811
    with pytest.raises(ValueError, match=message):
        await soul.workflows.save(T, "flow", {"steps": steps}, actor="admin")
