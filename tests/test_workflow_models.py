"""Saving a workflow: AI steps must name a model with a route (templates are left to the run)."""

from tests.test_run_search import ADMIN, api  # noqa: F401 (the fixture)


def agent(model: str) -> dict:
    return {"steps": [{"id": "ask", "use": "agent.run", "with": {"task": "Say hi", "model": model}}]}


async def test_unknown_model_is_refused_on_save(api):  # noqa: F811
    answer = await api.post("/api/workflows", headers=ADMIN, json={"name": "hi", "definition": agent("qwen-missing")})
    assert answer.status_code in (400, 422)
    assert "no AI route named 'qwen-missing'" in answer.text


async def test_a_templated_model_is_left_to_the_run(api):  # noqa: F811
    answer = await api.post(
        "/api/workflows", headers=ADMIN, json={"name": "hi", "definition": agent("{{ input.model }}")}
    )
    assert answer.status_code < 300
