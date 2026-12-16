"""CRM records in Soul's own store, and list.format."""

import httpx
import pytest

from app.config import Settings
from app.domain.records import Tenant
from app.engine.actions import ActionContext, ActionError
from app.records import BUILTIN
from app.records.base import RecordStore
from app.records.kv import KvRecords
from app.records.schema import CrmFields
from app.runtime import SoulRuntime
from tests.conftest import FAST_KDF, PASSPHRASE

T = "c" * 32


@pytest.fixture
async def soul(storage, tmp_path):
    runtime = SoulRuntime(
        Settings(data_dir=tmp_path, worker_concurrency=0),
        storage=storage,
        http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
        kdf=FAST_KDF,
    )
    await storage.tenants.ensure(Tenant("Default", id=T))
    await runtime.vault_admin.initialize(PASSPHRASE, actor="admin")
    yield runtime
    await runtime.http.aclose()


def _ctx(soul, connection: str | None = BUILTIN) -> ActionContext:
    return ActionContext(T, "run", "step", connection, soul.broker)


async def _do(soul, key: str, params: dict, connection: str | None = BUILTIN):
    return (await soul.actions.get(key).run(_ctx(soul, connection), params))["value"]


def test_fields_are_cleaned_and_checked():
    deal = CrmFields.clean("deals", {"title": " Big ", "amount": "1,250.50", "follow_up": "2026-12-31"}, whole=True)
    assert (deal["title"], deal["amount"], deal["follow_up"], deal["stage"], deal["company"]) == (
        "Big",
        1250.5,
        "2026-12-31",
        "New",
        "",
    )  # a new record has every field
    assert CrmFields.clean("deals", {"company": "Acme"}, whole=True)["title"] == "Acme"  # named after who it is with
    assert CrmFields.clean("contacts", {"email": " Dana@Acme.TEST ", "tags": "vip, new,,"}, whole=True)["tags"] == [
        "vip",
        "new",
    ]
    assert CrmFields.clean("deals", {"stage": "Won"}, whole=False) == {"stage": "Won"}  # changes add no defaults
    wrong = [
        ("deals", {"stage": "Maybe"}),
        ("deals", {"amount": "lots"}),
        ("deals", {"follow_up": "2026-13-40"}),
        ("contacts", {"colour": "red"}),
        ("notes", {"kind": "gossip"}),
    ]
    for table, bad in wrong:
        with pytest.raises(ActionError):
            CrmFields.clean(table, bad, whole=True)
    with pytest.raises(ActionError):
        CrmFields.table("secrets")


def test_where_compares_text_numbers_and_lists():
    deal = {"stage": "Proposal", "amount": 900, "follow_up": "2026-12-01", "tags": ["vip"], "note": ""}
    matches = RecordStore.matches
    assert matches(deal, {"stage": "Proposal"}) and not matches(deal, {"stage": "Won"})
    assert matches(deal, {"stage": {"in": ["New", "Proposal"]}, "amount": {"gt": 1000 - 200}})
    assert matches(deal, {"follow_up": {"lte": "2026-12-01"}}) and not matches(
        deal, {"follow_up": {"lt": "2026-12-01"}}
    )
    assert matches(deal, {"stage": {"not_in": ["Won", "Lost"]}, "tags": {"contains": "VIP"}})
    assert matches(deal, {"note": {"empty": True}})
    assert RecordStore.ordered([{"a": "1"}, {"a": ""}, {"a": "2"}], "-a") == [{"a": "2"}, {"a": "1"}, {"a": ""}]


async def test_a_record_is_made_read_changed_found_and_deleted(soul):
    made = await _do(soul, "record.create", {"table": "deals", "fields": {"title": "A", "amount": 500}})
    assert made["id"] and made["stage"] == "New" and made["created_at"]
    assert (await _do(soul, "record.get", {"table": "deals", "id": made["id"]}))["title"] == "A"
    assert await _do(soul, "record.get", {"table": "deals", "id": "nope"}) == {}
    changed = await _do(soul, "record.update", {"table": "deals", "id": made["id"], "fields": {"stage": "Won"}})
    assert (changed["stage"], changed["title"]) == ("Won", "A")
    await _do(soul, "record.create", {"table": "deals", "fields": {"title": "B", "amount": 100}})
    won = await _do(soul, "record.find", {"table": "deals", "where": {"stage": "Won"}})
    assert [d["title"] for d in won] == ["A"]
    biggest = await _do(soul, "record.find", {"table": "deals", "sort": "-amount", "limit": 1})
    assert biggest[0]["title"] == "A"
    assert (await _do(soul, "record.delete", {"table": "deals", "id": made["id"]}))["deleted"] is True
    assert len(await _do(soul, "record.find", {"table": "deals"})) == 1


async def test_tables_do_not_mix_and_updating_a_missing_record_is_a_plain_error(soul):
    await _do(soul, "record.create", {"table": "contacts", "fields": {"name": "Dana"}})
    assert await _do(soul, "record.find", {"table": "deals"}) == []
    with pytest.raises(ActionError, match="no deal"):
        await _do(soul, "record.update", {"table": "deals", "id": "ghost", "fields": {"title": "x"}})
    with pytest.raises(ActionError, match="needs a record store"):
        await _do(soul, "record.find", {"table": "deals"}, connection=None)


async def test_each_organization_has_its_own_records(soul):
    other = KvRecords(soul.kv, "d" * 32)
    await other.create("contacts", {"name": "Other"})
    assert await _do(soul, "record.find", {"table": "contacts"}) == []


async def test_list_format_writes_one_line_for_each_item(soul):
    items = [{"title": "A", "amount": 5, "who": None}, {"title": "B"}, "plain"]
    done = await soul.actions.get("list.format").run(_ctx(soul), {"items": items, "line": "- {title} ({amount}){who}"})
    assert done["count"] == 3 and done["text"].split("\n") == ["- A (5)", "- B ()", "-  ()"]
    joined = await soul.actions.get("list.format").run(
        _ctx(soul), {"items": items[:2], "line": "{title}", "separator": ", "}
    )
    assert joined["text"] == "A, B"
    with pytest.raises(ActionError):
        await soul.actions.get("list.format").run(_ctx(soul), {"items": "no", "line": "x"})
