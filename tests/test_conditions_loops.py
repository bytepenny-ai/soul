"""`when` steps (skipped unless true) and `for_each` (once per item, each journaled, so retries resume and replays
forget items too)."""

import json

import pytest

from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import RunStatus, StepStatus
from app.engine.conditions import Condition, ConditionGroup
from tests.conftest import PASSPHRASE
from tests.test_engine import soul  # noqa: F401  (the fixture)

ITEMS = [{"name": "a", "level": "high"}, {"name": "b", "level": "low"}, {"name": "c", "level": "high"}]


@pytest.mark.parametrize(
    ("op", "value", "to", "expected"),
    [
        ("equals", 3, "3", True),
        ("not_equals", "a", "b", True),
        ("contains", "Server DOWN now", "down", True),
        ("contains", ["x", "y"], "y", True),
        ("not_contains", "all good", "down", True),
        ("starts_with", "URGENT: disk", "urgent", True),
        ("greater_than", "12.5", 10, True),
        ("greater_than", [1, 2, 3], 2, True),  # a list by its length
        ("less_than", "abc", 5, False),  # not a number: false, no error
        ("is_empty", [], None, True),
        ("not_empty", "x", None, True),
        ("is_true", "yes", None, True),
        ("is_false", True, None, False),
    ],
)
def test_each_condition(op, value, to, expected):
    assert Condition(value="{{ v }}", op=op, to=to).holds({"v": value}) is expected


def test_groups_and_a_missing_operand():
    scope = {"n": 5}
    yes, no = {"value": "{{ n }}", "op": "greater_than", "to": 1}, {"value": "{{ n }}", "op": "less_than", "to": 1}
    assert ConditionGroup(any=[yes, no]).holds(scope) and not ConditionGroup(all=[yes, no]).holds(scope)
    with pytest.raises(ValueError):
        Condition(value="x", op="equals")
    with pytest.raises(ValueError):
        ConditionGroup(all=[yes], any=[no])


async def _flow(soul, steps: list[dict]) -> None:  # noqa: F811
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    connection = await soul.connections.create(T, "slack", "Team", {"token": "xoxb"}, actor="admin")
    for step in steps:
        if step["use"].startswith("slack."):
            step["connection"] = connection.id
    await soul.workflows.save(T, "flow", {"steps": steps}, actor="admin")


async def test_a_false_condition_skips_the_step(soul):  # noqa: F811
    tell = {"channel": "#ops", "text": "{{ input.text }}"}
    await _flow(
        soul,
        [
            {
                "id": "tell",
                "use": "slack.post_message",
                "when": {"value": "{{ input.text }}", "op": "contains", "to": "urgent"},
                "with": tell,
            }
        ],
    )
    quiet = await soul.runs.start(T, "flow", {"text": "all fine"}, actor="admin")
    loud = await soul.runs.start(T, "flow", {"text": "URGENT: disk full"}, actor="admin")
    await soul.worker.drain()
    quiet, steps = await soul.runs.get(T, quiet.id)
    assert quiet.status is RunStatus.SUCCEEDED and steps[0].status is StepStatus.SKIPPED and quiet.output is None
    assert (await soul.runs.get(T, loud.id))[0].status is RunStatus.SUCCEEDED
    assert len([c for c in soul.api.calls if c.url.host == "slack.com"]) == 1


async def test_a_loop_runs_per_item_with_a_condition_per_item(soul):  # noqa: F811
    await _flow(
        soul,
        [
            {
                "id": "each",
                "use": "slack.post_message",
                "for_each": "{{ input.items }}",
                "when": {"value": "{{ item.level }}", "op": "equals", "to": "high"},
                "with": {"channel": "#ops", "text": "{{ index }}: {{ item.name }}"},
            }
        ],
    )
    run = await soul.runs.start(T, "flow", {"items": ITEMS}, actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED and len(run.output) == 2
    assert [(s.step_key, s.status) for s in steps] == [
        ("each#0", StepStatus.SUCCEEDED),
        ("each#1", StepStatus.SKIPPED),
        ("each#2", StepStatus.SUCCEEDED),
        ("each", StepStatus.SUCCEEDED),
    ]
    texts = [json.loads(c.content)["text"] for c in soul.api.calls if c.url.host == "slack.com"]
    assert texts == ["0: a", "2: c"]
    await soul.runs.replay(T, run.id, "each", actor="admin")
    await soul.worker.drain()
    assert len([c for c in soul.api.calls if c.url.host == "slack.com"]) == 4  # the replay reran the items


async def test_a_failed_item_retries_from_where_it_stopped(soul):  # noqa: F811
    await _flow(
        soul,
        [
            {
                "id": "each",
                "use": "slack.post_message",
                "for_each": "{{ input.items }}",
                "with": {"channel": "#ops", "text": "{{ item.name }}"},
                "retry": {"backoff_seconds": 0},
            }
        ],
    )
    soul.api.fail_once = {"b"}
    run = await soul.runs.start(T, "flow", {"items": ITEMS}, actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED
    texts = [json.loads(c.content)["text"] for c in soul.api.calls if c.url.host == "slack.com"]
    assert texts == ["a", "b", "b", "c"]  # "a" not resent when "b" retried
    assert [s.attempt for s in steps if s.step_key == "each#1"] == [2]


async def test_bad_loops_fail_plainly(soul):  # noqa: F811
    await _flow(
        soul,
        [
            {
                "id": "each",
                "use": "slack.post_message",
                "for_each": "{{ input.items }}",
                "max_items": 2,
                "with": {"channel": "#x", "text": "t"},
            }
        ],
    )
    many = await soul.runs.start(T, "flow", {"items": ITEMS}, actor="admin")
    text = await soul.runs.start(T, "flow", {"items": "not a list"}, actor="admin")
    await soul.worker.drain()
    assert "more than max_items" in (await soul.runs.get(T, many.id))[0].error
    assert "not a list" in (await soul.runs.get(T, text.id))[0].error


async def test_a_loop_over_lists_goes_flat_and_missing_fields_are_empty(soul):  # noqa: F811
    channels = [
        {"id": "C1", "messages": [{"text": "urgent: down"}, {"user": "U1"}]},
        {"id": "C2", "messages": [{"text": "hi"}]},
    ]
    await _flow(
        soul,
        [
            {
                "id": "read",
                "use": "http.request",
                "for_each": "{{ input.channels }}",
                "with": {"url": "https://api.test/history/{{ item.id }}"},
            },
            {
                "id": "alert",
                "use": "slack.post_message",
                "for_each": {"$flatten": "{{ input.channels_messages }}"},
                "when": {"value": "{{ item.text }}", "op": "contains", "to": "urgent"},
                "with": {"channel": "#oncall", "text": "{{ item.text }}"},
            },
        ],
    )
    nested = [{"value": c["messages"]} for c in channels]
    run = await soul.runs.start(T, "flow", {"channels": channels, "channels_messages": nested}, actor="admin")
    await soul.worker.drain()
    run, steps = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED, run.error
    alerts = [s for s in steps if s.step_key.startswith("alert#")]
    assert [s.status for s in alerts] == [
        StepStatus.SUCCEEDED,
        StepStatus.SKIPPED,
        StepStatus.SKIPPED,
    ]  # {"user"} has no text
    texts = [json.loads(c.content)["text"] for c in soul.api.calls if c.url.host == "slack.com"]
    assert texts == ["urgent: down"]


async def test_reading_a_skipped_steps_result_gives_nothing_not_a_failure(soul):  # noqa: F811
    """Like "summary when there are issues, no_issues otherwise", with an output reading both."""
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    steps = [
        {"id": "found", "use": "http.request", "with": {"url": "https://api.test/items"}},
        {
            "id": "some",
            "use": "http.request",
            "when": {"value": "{{ input.n }}", "op": "greater_than", "to": 0},
            "with": {"url": "https://api.test/some"},
        },
        {
            "id": "none",
            "use": "http.request",
            "when": {"value": "{{ input.n }}", "op": "equals", "to": 0},
            "with": {"url": "https://api.test/none"},
        },
        {
            "id": "tell",
            "use": "http.request",
            "with": {"url": "https://api.test/tell", "body": {"text": "none says: {{ steps.none.output.body.ok }}"}},
        },
    ]
    output = {"some": "{{ steps.some.output.status }}", "none": "{{ steps.none.output.body.ok }}"}
    await soul.workflows.save(T, "flow", {"steps": steps, "output": output}, actor="admin")
    run = await soul.runs.start(T, "flow", {"n": 3}, actor="admin")
    await soul.worker.drain()
    run, records = await soul.runs.get(T, run.id)
    assert run.status is RunStatus.SUCCEEDED, run.error
    assert run.output["none"] is None and run.output["some"] is not None
    tell = next(r for r in records if r.step_key == "tell")
    assert tell.input["body"]["text"] == "none says: "  # a skipped step reads empty in text
