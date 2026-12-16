"""The helper's model call via the gateway (/api/helper/chat), when an admin chose a route."""

from datetime import UTC, datetime

from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from tests.test_automation import ADMIN, ALICE, env  # noqa: F401 (the fixture)

BUILDER = {**ADMIN, "X-Soul-Role": "builder"}
ASK = {"route": "smart", "messages": [{"role": "user", "content": "Draft a workflow"}]}


async def test_the_helper_asks_through_a_route_and_its_cost_is_counted(env):  # noqa: F811
    soul, client, services = env
    services.script = [{"role": "assistant", "content": '{"summary": "ok"}'}]
    await soul.storage.gateway.save_route(ModelRoute(T, "smart", "openai_compatible", "https://llm.test/v1", "m"))
    answer = await client.post("/api/helper/chat", headers=BUILDER, json=ASK)
    assert answer.status_code == 200 and answer.json() == {"text": '{"summary": "ok"}', "route": "smart"}
    since = datetime(2000, 1, 1, tzinfo=UTC)
    assert "ai-helper" in await soul.storage.gateway.usage_by_workflow(T, since)  # its cost, under its own name


async def test_an_unknown_route_is_a_clear_error_and_users_cant_use_it(env):  # noqa: F811
    _, client, _ = env
    missing = await client.post("/api/helper/chat", headers=ADMIN, json={**ASK, "route": "nope"})
    assert missing.status_code == 502 and "nope" in missing.json()["detail"]
    assert (await client.post("/api/helper/chat", headers=ALICE, json=ASK)).status_code == 403
