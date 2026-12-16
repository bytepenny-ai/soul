"""The AI helper's side in Soul: its knowledge (guide, recipes) and the draft check. Every JSON example is checked
against the real catalog, so the helper never learns a missing action or field."""

import json
import re

import pytest

from app.domain.records import DEFAULT_TENANT_ID as T
from app.helper.knowledge import HelperKnowledge
from app.services.draft_check import DraftChecker
from tests.test_connection_test import ADMIN, ALICE
from tests.test_connection_test import client as soul_client  # noqa: F401  (the fixture)

BLOCK = re.compile(r"```json\n(.*?)```", re.S)


def _examples() -> list[dict]:
    knowledge = HelperKnowledge()
    found = [json.loads(block) for r in knowledge.recipes for block in BLOCK.findall(r.text)]  # recipes: whole JSON
    for block in BLOCK.findall(knowledge.guide):  # the guide shows fragments too
        try:
            found.append(json.loads(block))
        except ValueError:
            continue
    return [f for f in found if isinstance(f, dict) and "steps" in f]


def test_the_knowledge_has_recipes():
    knowledge = HelperKnowledge()
    assert "for_each" in knowledge.guide and "when" in knowledge.guide
    assert len(knowledge.recipes) >= 10 and all(r.title and "```json" in r.text for r in knowledge.recipes)


@pytest.mark.parametrize("example", _examples(), ids=lambda e: "-".join(s["id"] for s in e["steps"]))
async def test_every_example_uses_real_actions_and_fields(example, soul_client):  # noqa: F811
    checker = DraftChecker(soul_client.soul.storage, soul_client.soul.actions)
    placeholders = ("account", "no AI route named '<route>'", "replace the placeholder")  # examples leave these
    problems = [p for p in await checker.check(T, example) if not any(x in p for x in placeholders)]
    assert problems == []


async def test_a_draft_is_checked_without_saving(soul_client):  # noqa: F811
    body = {"connector": "slack", "name": "Team", "secret": {"token": "good"}}
    slack = (await soul_client.post("/api/connections", headers=ADMIN, json=body)).json()["id"]
    good = {
        "steps": [
            {"id": "read", "use": "slack.read_messages", "connection": slack, "with": {"channel": "C1"}},
            {
                "id": "say",
                "use": "slack.post_message",
                "connection": slack,
                "for_each": "{{ steps.read.output.value }}",
                "when": {"value": "{{ item.text }}", "op": "contains", "to": "x"},
                "with": {"channel": "#a", "text": "{{ item.text }}"},
            },
        ]
    }
    check = await soul_client.post(
        "/api/helper/check",
        headers=ADMIN,
        json={"definition": good, "trigger": {"kind": "schedule", "config": {"cron": "0 8 * * *"}}},
    )
    assert check.json() == {"problems": []}
    assert (await soul_client.get("/api/workflows", headers=ADMIN)).json() == []
    bad = {
        "steps": [
            {"id": "a", "use": "slack.nope", "with": {}},
            {"id": "b", "use": "slack.post_message", "with": {"text": "{{ steps.c.output }} {{ item }}", "colour": 1}},
            {"id": "c", "use": "zendesk.search", "connection": slack, "with": {"query": "x"}},
        ]
    }
    trigger = {"kind": "poll", "config": {"use": "zendesk.search", "with": {}}}
    problems = (
        await soul_client.post("/api/helper/check", headers=ADMIN, json={"definition": bad, "trigger": trigger})
    ).json()["problems"]
    text = "\n".join(problems)
    for expected in (
        "no action 'slack.nope'",
        "fill in channel",
        "no field colour",
        "choose an account for slack",
        "don't run before it: c",
        "no for_each",
        "is for slack, not zendesk",
        "The trigger: choose an account",
    ):
        assert expected in text, expected
    broken = await soul_client.post("/api/helper/check", headers=ADMIN, json={"definition": {"steps": []}})
    assert broken.json()["problems"][0].startswith("Not valid")


async def test_only_builders_reach_the_helper(soul_client):  # noqa: F811
    assert (await soul_client.get("/api/helper/knowledge", headers=ALICE)).status_code == 403
    assert (await soul_client.get("/api/helper/knowledge", headers=ADMIN)).json()["recipes"]


async def test_a_field_read_off_a_list_is_caught(soul_client):  # noqa: F811
    draft = {
        "steps": [
            {"id": "channels", "use": "slack.list_channels", "with": {}},
            {"id": "read", "use": "slack.read_messages", "with": {"channel": "{{ steps.channels.output.value.id }}"}},
            {
                "id": "each",
                "use": "slack.read_messages",
                "for_each": "{{ steps.channels.output.value }}",
                "with": {"channel": "{{ item.id }}"},
            },
            {
                "id": "first",
                "use": "slack.post_message",
                "with": {"channel": "{{ steps.channels.output.value.0.id }}", "text": "{{ steps.each.output.0 }}"},
            },
            {
                "id": "bad",
                "use": "slack.post_message",
                "with": {"channel": "#a", "text": "{{ steps.each.output.value }}"},
            },
        ]
    }
    checker = DraftChecker(soul_client.soul.storage, soul_client.soul.actions)
    problems = [p for p in await checker.check(T, draft) if "account" not in p]
    problems = [p for p in problems if "never used" not in p]
    assert len(problems) == 2
    assert problems[0].startswith("Step 2 (read): steps.channels.output.value is a list") and "item.id" in problems[0]
    assert problems[1].startswith("Step 5 (bad): steps.each.output is a list")
    connectors = (await soul_client.get("/api/connectors", headers=ADMIN)).json()
    slack = next(c for c in connectors if c["connector"] == "slack")
    assert {a["key"]: a["returns"] for a in slack["actions"]}["slack.read_messages"] == "list"


async def test_a_loop_over_a_loop_of_lists_needs_flatten(soul_client):  # noqa: F811
    steps = [
        {"id": "channels", "use": "slack.list_channels", "with": {}},
        {
            "id": "read",
            "use": "slack.read_messages",
            "for_each": "{{ steps.channels.output.value }}",
            "with": {"channel": "{{ item.id }}"},
        },
        {
            "id": "alert",
            "use": "slack.post_message",
            "for_each": "{{ steps.read.output }}",
            "with": {"channel": "#x", "text": "{{ item.text }}"},
        },
    ]
    checker = DraftChecker(soul_client.soul.storage, soul_client.soul.actions)
    problems = [p for p in await checker.check(T, {"steps": steps}) if "account" not in p]
    assert len(problems) == 1 and "$flatten" in problems[0]
    steps[2]["for_each"] = {"$flatten": "{{ steps.read.output }}"}
    assert [p for p in await checker.check(T, {"steps": steps}) if "account" not in p] == []


async def test_saving_refuses_a_step_that_isnt_there(soul_client):  # noqa: F811
    renamed = {
        "steps": [{"id": "fetchw", "use": "http.request", "with": {"url": "https://x.test"}}],
        "output": {"stars": "{{ steps.fetch.output.body.stars }}"},
    }
    saved = await soul_client.post("/api/workflows", headers=ADMIN, json={"name": "renamed", "definition": renamed})
    assert saved.status_code == 400 and "The output uses steps that don't exist: fetch" in saved.json()["detail"]
    renamed["output"] = {"stars": "{{ steps.fetchw.output.body.stars }}"}
    assert (
        await soul_client.post("/api/workflows", headers=ADMIN, json={"name": "renamed", "definition": renamed})
    ).status_code == 201


async def test_list_actions_describe_their_items(soul_client):  # noqa: F811
    connectors = (await soul_client.get("/api/connectors", headers=ADMIN)).json()
    actions = {a["key"]: a for c in connectors for a in c["actions"]}
    lists = [a for a in actions.values() if a["returns"] == "list"]
    assert lists and all(a["item_fields"] for a in lists)
    assert (
        "text" in actions["slack.read_messages"]["item_fields"]
        and "channel" not in actions["slack.read_messages"]["item_fields"]
    )


async def test_a_read_whose_result_is_never_used_is_caught(soul_client):  # noqa: F811
    steps = [
        {"id": "hn", "use": "hackernews.search", "with": {"query": "llm"}},
        {"id": "digest", "use": "agent.run", "with": {"model": "m", "task": "Summarise the posts you were given"}},
    ]
    from app.domain.gateway import ModelRoute

    await soul_client.soul.storage.gateway.save_route(ModelRoute(T, "m", "anthropic", "https://c.test/v1", "m"))
    checker = DraftChecker(soul_client.soul.storage, soul_client.soul.actions)
    problems = await checker.check(T, {"steps": steps})
    assert len(problems) == 1 and problems[0].startswith("Step 1 (hn): its result is never used")
    steps[1]["with"]["task"] = "Summarise: {{ steps.hn.output.value }}"
    assert await checker.check(T, {"steps": steps}) == []


async def test_an_agent_needs_a_real_route(soul_client):  # noqa: F811
    from app.domain.gateway import ModelRoute

    await soul_client.soul.storage.gateway.save_route(ModelRoute(T, "claude", "anthropic", "https://c.test/v1", "m"))
    steps = [{"id": "a", "use": "agent.run", "with": {"model": "<route>", "task": "hi"}}]
    checker = DraftChecker(soul_client.soul.storage, soul_client.soul.actions)
    (problem,) = await checker.check(T, {"steps": steps})
    assert "no AI route named '<route>'" in problem and "Routes: claude" in problem
    steps[0]["with"]["model"] = "claude"
    assert await checker.check(T, {"steps": steps}) == []
