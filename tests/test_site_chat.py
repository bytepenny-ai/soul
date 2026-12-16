"""The website chat agent: the widget's site check, answers from knowledge via the gateway, a details-only log, the
hand-off and knowledge limits."""

import json

import pytest

from app.domain.deployments import Deployment
from app.domain.records import DEFAULT_TENANT_ID as T
from app.sitechat.actions import SiteChatLog
from app.sitechat.agent import TEMPLATE, SiteAgent, SiteChatRefused
from app.sitechat.knowledge import MAX_SECTION_BYTES, KnowledgeError
from tests.test_gateway import soul as soul  # noqa: F401  (the fixture)

PUBLIC = f"{T}.secret-part"
ASK = [{"role": "user", "content": "When are you open?"}]


async def _deploy(soul, workflows: list[str] | None = None) -> None:  # noqa: F811
    settings = {"company": "Acme", "bot_name": "Ada", "allowed_sites": "acme.com", "ai_route": "smart", "welcome": "Hi"}
    resources = {"public_id": PUBLIC, "workflows": workflows or []}
    await soul.storage.deployments.save(Deployment(T, TEMPLATE, settings, resources, "admin"))


def test_only_the_allowed_sites_and_their_subdomains():
    assert SiteAgent.allowed("https://acme.com", "acme.com, https://shop.example.org/")
    assert SiteAgent.allowed("https://www.acme.com", "acme.com")
    assert SiteAgent.allowed("https://shop.example.org", "acme.com, https://shop.example.org/")
    assert not SiteAgent.allowed("https://notacme.com", "acme.com")
    assert not SiteAgent.allowed("", "acme.com")


async def test_a_visitor_gets_an_answer_and_only_details_are_logged(soul):  # noqa: F811
    await _deploy(soul)
    await soul.site_agent.knowledge.save(T, TEMPLATE, "Hours", "Open Sunday to Thursday, 9 to 17.")
    site = await soul.site_agent.site(PUBLIC, "https://www.acme.com")
    reply = await soul.site_agent.answer(site, "conversation-1", "https://www.acme.com/contact?x=1", ASK)
    assert reply == "done"
    sent = json.loads(soul.models.requests[-1].content)
    assert "Open Sunday to Thursday" in sent["messages"][0]["content"] and "Ada" in sent["messages"][0]["content"]
    rows = (await SiteChatLog(soul.storage).run(_context(), {}))["value"]
    assert (
        len(rows) == 1
        and rows[0]["page"] == "/contact"
        and rows[0]["messages"] == 1
        and rows[0]["outcome"] == "Answered"
    )
    assert "Open" not in json.dumps(rows) and "When are you open" not in json.dumps(rows)  # no text kept


async def test_other_sites_and_wrong_ids_are_refused(soul):  # noqa: F811
    await _deploy(soul)
    with pytest.raises(SiteChatRefused) as refused:
        await soul.site_agent.site(PUBLIC, "https://evil.example")
    assert refused.value.status == 403
    with pytest.raises(SiteChatRefused) as missing:
        await soul.site_agent.site(f"{T}.guessed", "https://acme.com")
    assert missing.value.status == 404


def test_a_conversation_must_end_with_the_visitor_and_stay_small():
    with pytest.raises(SiteChatRefused):
        SiteAgent.turns([{"role": "assistant", "content": "hi"}])
    with pytest.raises(SiteChatRefused):
        SiteAgent.turns([{"role": "user", "content": "x" * 2001}])
    assert SiteAgent.turns([{"role": "system", "content": "x"}, *ASK][-1:]) == ASK


async def test_a_handoff_needs_an_email_and_marks_the_conversation(soul):  # noqa: F811
    await _deploy(soul)
    site = await soul.site_agent.site(PUBLIC, "https://acme.com")
    with pytest.raises(SiteChatRefused):
        await soul.site_agent.handoff(site, "conversation-2", "/", {"email": "nope", "message": "hi"}, [])
    await soul.site_agent.handoff(site, "conversation-2", "/", {"email": "dana@acme.co.il", "message": "call me"}, ASK)
    rows = (await SiteChatLog(soul.storage).run(_context(), {}))["value"]
    assert rows[0]["outcome"] == "Handed off" and rows[0]["messages"] == 0


async def test_knowledge_has_limits_and_refuses_local_pages(soul):  # noqa: F811
    knowledge = soul.site_agent.knowledge
    with pytest.raises(KnowledgeError):
        await knowledge.save(T, TEMPLATE, "Big", "x" * (MAX_SECTION_BYTES + 1))
    first = await knowledge.save(T, TEMPLATE, "Prices", "Basic plan: 10")
    again = await knowledge.save(T, TEMPLATE, "Prices", "Pro plan: 20")
    assert first.id == "prices" and again.id == "prices-2"
    assert "## Prices\nBasic plan: 10" in await knowledge.prompt_text(T, TEMPLATE)
    with pytest.raises(KnowledgeError):
        await knowledge.import_page(T, TEMPLATE, "http://127.0.0.1:8430/api/vault")


def _context():
    from app.engine.actions import ActionContext

    return ActionContext(T, "", "dashboard", None, None)


async def test_the_daily_limit_stops_answers_for_the_whole_chat(soul):  # noqa: F811
    await _deploy(soul)
    deployment = (await soul.storage.deployments.list(T))[0]
    deployment.settings["daily_limit"] = "1"
    await soul.storage.deployments.save(deployment)
    site = await soul.site_agent.site(PUBLIC, "https://acme.com")
    await soul.site_agent.answer(site, "conversation-a", "/", ASK)
    with pytest.raises(SiteChatRefused) as refused:
        await soul.site_agent.answer(site, "conversation-b", "/", ASK)
    assert refused.value.status == 503


async def test_the_bot_check_runs_once_per_conversation_and_before_a_handoff(soul, monkeypatch):  # noqa: F811
    await _deploy(soul)
    deployment = (await soul.storage.deployments.list(T))[0]
    deployment.resources["connections"] = {"bot_check": "turnstile-connection"}
    await soul.storage.deployments.save(deployment)
    seen: list[str] = []

    async def passed(tenant: str, connection: str, token: str) -> bool:
        seen.append(token)
        return token == "good"

    monkeypatch.setattr(soul.site_agent.bot_check, "passed", passed)
    site = await soul.site_agent.site(PUBLIC, "https://acme.com")
    with pytest.raises(SiteChatRefused) as refused:
        await soul.site_agent.answer(site, "conversation-c", "/", ASK)
    assert refused.value.status == 403
    await soul.site_agent.answer(site, "conversation-c", "/", ASK, bot_token="good")
    await soul.site_agent.answer(site, "conversation-c", "/", ASK)  # known now: no second check
    assert seen == ["", "good"]
    with pytest.raises(SiteChatRefused):
        await soul.site_agent.handoff(site, "conversation-d", "/", {"email": "a@b.co", "message": "hi"}, [])
    await soul.site_agent.answer(site, "conversation-e", "/", ASK, preview=True)  # Try it: signed in, no check
