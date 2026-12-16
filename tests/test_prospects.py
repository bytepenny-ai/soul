"""Prospect Finder and its pieces: text.parse, prospect cleaning, AI tools rewritten for the chosen search service, and
a prospect reviewed, imported and moved to the Sales Pipeline."""

import httpx
import pytest

from app.config import Settings
from app.domain.gateway import ModelRoute
from app.domain.records import Tenant
from app.domain.runs import RunStatus
from app.engine.actions import ActionError
from app.engine.data_actions import TextParseAction
from app.records.schema import CrmFields
from app.runtime import SoulRuntime
from app.usecases.adapters import SlotAdapters
from tests.conftest import FAST_KDF, PASSPHRASE
from tests.test_crm import _records, _run

T = "e" * 32
ANSWERS = {"ideal_customer": "Small accounting firms", "ai_route": "smart"}


@pytest.fixture
async def soul(storage, tmp_path):
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0, api_token="admin"),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    await runtime.connections.create(T, "brave_search", "Brave", {"token": "k"}, actor="admin")
    await storage.gateway.save_route(ModelRoute(T, "smart", "openai_compatible", "https://llm.test/v1", "m"))
    await runtime.deployer.deploy(T, "prospects", ANSWERS, {}, "admin")
    yield runtime
    await runtime.http.aclose()


async def test_text_parse_reads_json_inside_words_and_keeps_only_the_named_fields():
    answer = 'Here you go:\n```json\n[{"company": "Acme", "fit": 80, "extra": 1}, {"company": "Beta"}]\n```'
    out = await TextParseAction().run(None, {"text": answer, "fields": {"company": "", "fit": 0}})
    assert out == {"value": [{"company": "Acme", "fit": 80}, {"company": "Beta", "fit": 0}], "count": 2}
    with pytest.raises(ActionError, match="no JSON"):
        await TextParseAction().run(None, {"text": "nothing here"})


async def test_text_parse_reads_a_semicolon_csv_with_plain_column_names():
    text = "Company Name;Website\nAcme;acme.test\n;\nBeta;beta.test"
    out = await TextParseAction().run(None, {"text": text, "format": "csv"})
    assert out["value"] == [
        {"company_name": "Acme", "website": "acme.test"},
        {"company_name": "Beta", "website": "beta.test"},
    ]


def test_a_prospect_is_cleaned_and_its_website_written_one_way():
    made = CrmFields.clean(
        "prospects", {"company": "Acme", "website": "https://www.Acme.test/about?x=1", "fit": "85%"}, True
    )
    assert (made["website"], made["fit"], made["state"]) == ("acme.test", 85, "New")
    with pytest.raises(ActionError, match="between 0 and 100"):
        CrmFields.clean("prospects", {"fit": 120}, False)
    with pytest.raises(ActionError, match="state is one of"):
        CrmFields.clean("prospects", {"state": "Maybe"}, False)
    assert CrmFields.clean("notes", {"kind": "email_in"}, False) == {"kind": "email_in"}
    assert CrmFields.clean("contacts", {"status": ""}, False) == {"status": "active"}


def test_an_ai_step_gets_the_chosen_services_own_tool_and_connection():
    step = {
        "id": "s",
        "use": "agent.run",
        "with": {"tools": ["web_search.search", "web.read_page"], "connections": {"web_search": "c1"}},
    }
    for connector, tool in (
        ("brave_search", "brave_search.web_search"),
        ("exa", "exa.search"),
        ("serpapi", "serpapi.google_search"),
    ):
        out = SlotAdapters().apply({"steps": [step]}, {"web_search": ("web_search", connector)})["steps"][0]["with"]
        assert out["tools"] == [tool, "web.read_page"] and out["connections"] == {connector: "c1"}


async def test_the_paid_buttons_are_left_out_until_their_service_is_chosen(soul):
    board = await soul.dashboards.board(T, "prospects")
    keys = {a.key for a in board.actions}
    assert {"approve", "move", "find_now", "import"} <= keys
    assert not keys & {"find_contact", "check_email"}


async def test_an_imported_prospect_is_approved_and_moved_to_the_pipeline(soul):
    csv = (
        "company,website,contact,email,why\n"
        "Acme,https://www.acme.test/,Dana,DANA@acme.test,Uses paper\n"
        "Acme again,acme.test,,,"
    )
    run = await _run(soul, "pf-import", {"csv": csv, "source": "Trade fair"})
    assert run.status is RunStatus.SUCCEEDED, run.error
    [prospect] = await _records(soul, "prospects")  # the same website is one prospect
    assert (prospect["website"], prospect["source"], prospect["state"]) == ("acme.test", "Trade fair", "New")
    await _run(soul, "pf-approve", {"id": prospect["id"]})
    moved = await _run(soul, "pf-move", {"id": prospect["id"]})
    assert moved.status is RunStatus.SUCCEEDED, moved.error
    [contact] = await _records(soul, "contacts")
    [deal] = await _records(soul, "deals")
    [prospect] = await _records(soul, "prospects")
    assert (contact["email"], contact["origin"], deal["stage"], deal["source"]) == (
        "dana@acme.test",
        "Trade fair",
        "New",
        "prospect",
    )
    assert (prospect["state"], prospect["deal_id"]) == ("In pipeline", deal["id"])
    [why] = await _records(soul, "notes", deal_id=deal["id"])
    assert "Uses paper" in why["text"]
