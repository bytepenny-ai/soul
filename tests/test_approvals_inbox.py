"""The admins' approvals inbox: every approval with its workflow; admins can decide a user's, audited with that user."""

from app.domain.automation import Approval
from app.domain.records import DEFAULT_TENANT_ID as T
from tests.test_gateway import _client
from tests.test_gateway import soul as soul  # noqa: F401  (the fixture)

ADMIN = {"Authorization": "Bearer admin", "X-Soul-Role": "admin", "X-Soul-Actor": "dana", "X-Soul-User": "u-dana"}
USER = {"Authorization": "Bearer admin", "X-Soul-Role": "user", "X-Soul-Actor": "alice", "X-Soul-User": "u-alice"}


async def test_admins_see_and_decide_every_approval(soul):  # noqa: F811
    flow = {"steps": [{"id": "a", "use": "http.request", "with": {"url": "https://x.test"}}]}
    await soul.workflows.save(T, "refunds", flow, actor="admin")
    run = await soul.runs.start(T, "refunds", {}, actor="alice", started_by="u-alice")
    for_alice = Approval(T, run.id, "agent", "stripe.create_refund", {"amount": 50}, requested_for="u-alice")
    for_admins = Approval(T, run.id, "agent", "slack.post_message", {"channel": "#x"}, requested_for=None)
    await soul.storage.approvals.save(for_alice)
    await soul.storage.approvals.save(for_admins)
    async with await _client(soul) as client:
        inbox = (await client.get("/api/approvals", headers=ADMIN)).json()
        assert {(a["tool"], a["waiting_for"], a["workflow"]) for a in inbox} == {
            ("stripe.create_refund", "u-alice", "refunds"),
            ("slack.post_message", None, "refunds"),
        }
        assert (await client.get("/api/approvals", headers=USER)).status_code == 403
        decided = await client.post(
            f"/api/approvals/{for_alice.id}/approve", headers=ADMIN, json={"note": "Alice is away"}
        )
        assert decided.json()["status"] == "approved" and decided.json()["decided_by"] == "dana"
        again = await client.post(f"/api/approvals/{for_alice.id}/reject", headers=ADMIN, json={})
        assert again.status_code == 409
        assert [a["tool"] for a in (await client.get("/api/approvals", headers=ADMIN)).json()] == ["slack.post_message"]
        everything = (await client.get("/api/approvals?status=all", headers=ADMIN)).json()
        assert len(everything) == 2
    events = [e for e in await soul.storage.audit.events(T) if e.action == "approval.approved"]
    assert events[-1].detail["for_user"] == "u-alice"
