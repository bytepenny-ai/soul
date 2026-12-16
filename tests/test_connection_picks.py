"""Editor menus: a connection's service lists projects, boards or accounts, and params pick from them (`picks`,
/api/connections/{id}/picks/{name}). No real calls."""

import httpx
import pytest

from app.config import Settings
from app.connectors.catalog import ConnectorCatalog
from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.records import Tenant
from app.main import create_app
from app.runtime import SoulRuntime
from app.security import ApiToken
from app.usecases.catalog import UseCaseCatalog
from tests.conftest import FAST_KDF, PASSPHRASE

ADMIN = {"Authorization": "Bearer tok", "X-Soul-User": "u-admin", "X-Soul-Actor": "dana", "X-Soul-Role": "admin"}
ALICE = {"Authorization": "Bearer tok", "X-Soul-User": "u-alice", "X-Soul-Actor": "alice", "X-Soul-Role": "user"}
SEEN: list[httpx.Request] = []


def service(request: httpx.Request) -> httpx.Response:
    SEEN.append(request)
    if request.url.path == "/api/v4/projects":
        return httpx.Response(
            200,
            json=[
                {"path_with_namespace": "bytepenny/support", "name_with_namespace": "BytePenny / Support", "id": 1},
                {"path_with_namespace": "bytepenny/web", "name_with_namespace": "BytePenny / Web", "id": 2},
                {"path_with_namespace": "bytepenny/support", "name_with_namespace": "again", "id": 3},  # a repeat
                {"name_with_namespace": "no path", "id": 4},  # nothing to pick
            ],
        )
    if request.url.path == "/user/repos":
        return httpx.Response(200, json={"message": "not a list"})
    return httpx.Response(404)


@pytest.fixture
async def client(storage, tmp_path):
    SEEN.clear()
    soul = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="tok"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(service)),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await soul.vault_admin.initialize(PASSPHRASE, actor="admin")
    app = create_app(soul.settings, soul)
    app.state.soul, app.state.api_token = soul, ApiToken(soul.settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://soul") as c:
        c.soul = soul
        yield c
    await soul.http.aclose()


def test_every_pick_in_the_catalog_names_a_list_action_and_every_param_pick_exists():
    catalog = ConnectorCatalog(httpx.AsyncClient()).load()  # else the manifest check fails
    picked = {m.connector: m.picks for m in catalog.manifests.values() if m.picks}
    assert {"gitlab", "github", "jira", "slack", "trello"} <= set(picked)
    for connector, picks in picked.items():
        manifest = catalog.manifests[connector]
        for pick in picks.values():
            assert manifest.actions[pick.action].returns == "list"
        used = [p.pick for a in manifest.actions.values() for p in a.params.values() if p.pick]
        assert used and set(used) <= set(picks)  # no unused lists


def test_the_helpdesk_offers_the_ticket_places_of_each_ticket_service():
    soul_catalog = ConnectorCatalog(httpx.AsyncClient()).load()
    helpdesk = UseCaseCatalog(soul_catalog).load().templates["helpdesk"]
    pick = helpdesk.settings["ticket_target"].pick
    assert pick.slot == "ticket_store"
    for connector, name in pick.lists.items():
        assert name in soul_catalog.manifests[connector].picks
        assert connector in helpdesk.slots["ticket_store"].connectors


async def test_a_gitlab_connection_lists_its_projects_as_a_menu(client):
    body = {"connector": "gitlab", "name": "Main", "secret": {"token": "glpat-x", "host": "gitlab.test"}}
    made = (await client.post("/api/connections", headers=ADMIN, json=body)).json()
    got = await client.get(f"/api/connections/{made['id']}/picks/projects", headers=ADMIN)
    assert got.status_code == 200
    assert got.json() == [
        {"value": "bytepenny/support", "label": "BytePenny / Support"},
        {"value": "bytepenny/web", "label": "BytePenny / Web"},
    ]
    asked = SEEN[-1]
    assert asked.url.host == "gitlab.test" and asked.headers["Authorization"] == "Bearer glpat-x"
    assert asked.url.params["membership"] == "true" and asked.url.params["per_page"] == "100"


async def test_a_missing_connection_or_list_and_a_service_that_misbehaves_answer_plainly(client):
    body = {"connector": "gitlab", "name": "Main", "secret": {"token": "glpat-x", "host": "gitlab.test"}}
    made = (await client.post("/api/connections", headers=ADMIN, json=body)).json()
    assert (await client.get("/api/connections/nope/picks/projects", headers=ADMIN)).status_code == 404
    assert (await client.get(f"/api/connections/{made['id']}/picks/stars", headers=ADMIN)).status_code == 404
    github = {"connector": "github", "name": "Gh", "secret": {"token": "ghp_x"}}
    gh = (await client.post("/api/connections", headers=ADMIN, json=github)).json()
    answer = await client.get(f"/api/connections/{gh['id']}/picks/repos", headers=ADMIN)
    assert answer.status_code == 502 and "list" in answer.json()["detail"]


async def test_a_users_own_connection_is_listed_only_for_its_owner(client):
    body = {"connector": "gitlab", "name": "Mine", "secret": {"token": "glpat-x", "host": "gitlab.test"}}
    mine = (await client.post("/api/me/connections", headers=ALICE, json=body)).json()
    found = await client.get(f"/api/me/connections/{mine['id']}/picks/projects", headers=ALICE)
    assert [o["value"] for o in found.json()] == ["bytepenny/support", "bytepenny/web"]
    admin_view = await client.get(f"/api/connections/{mine['id']}/picks/projects", headers=ADMIN)
    assert admin_view.status_code == 404  # personal isn't company
    company = (await client.post("/api/connections", headers=ADMIN, json={**body, "name": "Co"})).json()
    assert (await client.get(f"/api/me/connections/{company['id']}/picks/projects", headers=ALICE)).status_code == 404


async def test_the_deploy_form_says_where_a_setting_can_be_picked(client):
    form = (await client.get("/api/usecases/helpdesk/deploy", headers=ADMIN)).json()
    target = next(s for s in form["settings"] if s["key"] == "ticket_target")
    assert target["pick"]["slot"] == "ticket_store" and target["pick"]["lists"]["gitlab"] == "projects"
    other = next(s for s in form["settings"] if s["key"] == "from_name")
    assert other["pick"] is None


async def test_the_connector_list_says_which_menus_a_connector_offers(client):
    connectors = (await client.get("/api/connectors", headers=ADMIN)).json()
    gitlab = next(c for c in connectors if c["connector"] == "gitlab")
    assert gitlab["picks"] == [{"name": "projects", "title": "List my projects"}]
    assert next(c for c in connectors if c["connector"] == "zendesk")["picks"] == []
    mine = (await client.get("/api/me/connectors", headers=ALICE)).json()
    assert next(c for c in mine if c["connector"] == "github")["picks"][0]["name"] == "repos"
