"""A system shared with teams (system_teams.py): only their members see its dashboard (/api/me/systems), its button
runs are shared with them, and its usage counts for the organization (/api/systems/usage)."""

import httpx
import pytest

from app.domain.gateway import ModelUsage
from app.main import create_app
from app.security import ApiToken
from tests.test_usecase_dashboard import _wait
from tests.test_usecase_dashboard import soul as board  # noqa: F401  (the fixture: a deployed helpdesk)
from tests.test_usecase_deploy import T
from tests.test_usecase_deploy import soul as _soul  # noqa: F401  (the fixture it builds on)


@pytest.fixture
async def client(board):  # noqa: F811
    app = create_app(board.settings, board)
    app.state.soul, app.state.api_token = board, ApiToken(board.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as found:
        found.soul = board
        yield found


@pytest.fixture
def headers(client):
    token = client.soul.settings.api_token

    def make(role: str, user: str = "", groups: str = "") -> dict:
        return {
            "Authorization": f"Bearer {token}",
            "X-Soul-Tenant": T,
            "X-Soul-Role": role,
            "X-Soul-User": user,
            "X-Soul-Groups": groups,
        }

    return make


async def test_only_the_systems_teams_see_and_use_it(client, headers):
    support, sales = headers("user", "u-dana", "g-support"), headers("user", "u-eli", "g-sales")
    assert (await client.get("/api/me/systems", headers=support)).json() == []  # no teams yet: admins only
    assert (await client.get("/api/me/systems/helpdesk/dashboard", headers=support)).status_code == 404
    answer = await client.put("/api/systems/helpdesk/groups", headers=headers("admin"), json={"groups": ["g-support"]})
    assert answer.json() == {"template": "helpdesk", "groups": ["g-support"]}
    listed = (await client.get("/api/me/systems", headers=support)).json()
    assert listed == [{"template": "helpdesk", "title": "Customer Helpdesk", "dashboard": True}]
    assert (await client.get("/api/me/systems/helpdesk/dashboard", headers=support)).status_code == 200
    assert (await client.get("/api/me/systems", headers=sales)).json() == []
    assert (await client.get("/api/me/systems/helpdesk/dashboard", headers=sales)).status_code == 404
    # a member's button run is shared with the team; the other team can't see it
    started = await client.post(
        "/api/me/systems/helpdesk/dashboard/actions/close", headers=support, json={"row_id": "2"}
    )
    run_id = started.json()["run_id"]
    await _wait(client.soul, run_id)
    assert (await client.get(f"/api/me/runs/{run_id}", headers=support)).status_code == 200
    assert (await client.get(f"/api/me/runs/{run_id}", headers=sales)).status_code == 404
    teams = (await client.get("/api/systems", headers=headers("admin"))).json()[0]["groups"]
    form = (await client.get("/api/usecases/helpdesk/deploy", headers=headers("admin"))).json()
    assert teams == form["groups"] == ["g-support"]  # the update form shows them too


async def test_only_admins_set_the_teams(client, headers):
    body = {"groups": ["*"]}
    assert (await client.put("/api/systems/helpdesk/groups", headers=headers("builder"), json=body)).status_code == 403
    assert (await client.put("/api/systems/nothing/groups", headers=headers("admin"), json=body)).status_code == 404


async def test_a_systems_usage_counts_for_the_organization_not_the_person(client, headers):
    support = headers("user", "u-dana", "g-support")
    await client.put("/api/systems/helpdesk/groups", headers=headers("admin"), json={"groups": ["*"]})
    started = await client.post(
        "/api/me/systems/helpdesk/dashboard/actions/close", headers=support, json={"row_id": "2"}
    )
    run_id = started.json()["run_id"]
    await _wait(client.soul, run_id)
    workflow = started.json()["workflow"]
    await client.soul.storage.gateway.add_usage(ModelUsage(T, "fast", None, 40, 10, 0.0, True, workflow, run_id))
    used = (await client.get("/api/systems/usage", headers=headers("admin"))).json()["systems"]
    helpdesk = next(s for s in used if s["template"] == "helpdesk")
    assert helpdesk["runs"] >= 1 and (helpdesk["ai_input_tokens"], helpdesk["ai_output_tokens"]) == (40, 10)
    mine = (await client.get("/api/me/usage", headers=support)).json()["workflows"]
    assert mine == []  # the organization's run, not Dana's
