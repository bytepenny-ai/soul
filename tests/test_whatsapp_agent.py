"""The WhatsApp agent: Meta's webhook check and signature, answers from the company's number, sealed 24-hour memory,
dropped repeats, hand-off pause, and a log without text or phones."""

import asyncio
import hashlib
import hmac
import json

import pytest

from app.domain.deployments import Deployment
from app.domain.records import DEFAULT_TENANT_ID as T
from app.sitechat.actions import SiteChatLog
from app.whatsapp.agent import MEDIA_REPLY, PERSON, TEMPLATE, WhatsAppRefused
from app.whatsapp.webhook import Webhook
from tests.test_gateway import soul as soul  # noqa: F401  (the fixture)

PUBLIC = f"{T}.secret-part"
APP_SECRET = "0123456789abcdef0123456789abcdef"
PHONE = "972501234567"


def _body(text: str, message_id: str = "wamid.1", kind: str = "text") -> bytes:
    message = {"from": PHONE, "id": message_id, "type": kind}
    if kind == "text":
        message["text"] = {"body": text}
    return json.dumps({"entry": [{"changes": [{"value": {"messages": [message]}}]}]}).encode()


def _sign(body: bytes, secret: str = APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _deploy(soul, after_handoff: str = "pause", workflows: list[str] | None = None) -> list[tuple]:  # noqa: F811
    settings = {"company": "Acme", "bot_name": "Ada", "ai_route": "smart", "after_handoff": after_handoff}
    resources = {
        "public_id": PUBLIC,
        "verify_token": "verify-me",
        "workflows": workflows or [],
        "connections": {"whatsapp": "wa-connection"},
    }
    await soul.storage.deployments.save(Deployment(T, TEMPLATE, settings, resources, "admin"))
    await soul.whatsapp_agent.secrets.save(T, TEMPLATE, APP_SECRET)
    sent: list[tuple] = []

    async def send(tenant: str, connection: str, phone: str, text: str) -> bool:
        sent.append((connection, phone, text))
        return True

    soul.whatsapp_agent.sender.send = send
    return sent


async def _receive(soul, body: bytes) -> int:  # noqa: F811
    taken = await soul.whatsapp_agent.receive(PUBLIC, body, _sign(body))
    await asyncio.gather(*list(soul.whatsapp_agent.tasks))
    return taken


def test_signature_and_messages_are_read_from_the_raw_body():
    body = _body("hi")
    assert Webhook.signed(body, _sign(body), APP_SECRET)
    assert not Webhook.signed(body, _sign(body, "another-secret-0000000000000000"), APP_SECRET)
    assert not Webhook.signed(body, "", APP_SECRET)
    [message] = Webhook.messages(body)
    assert (message.phone, message.message_id, message.text) == (PHONE, "wamid.1", "hi")
    assert Webhook.messages(b"not json") == [] and Webhook.messages(b'{"entry": [{"changes": [{}]}]}') == []


async def test_meta_check_needs_the_systems_verify_token(soul):  # noqa: F811
    await _deploy(soul)
    assert await soul.whatsapp_agent.verify(PUBLIC, "subscribe", "verify-me", "12345") == "12345"
    with pytest.raises(WhatsAppRefused):
        await soul.whatsapp_agent.verify(PUBLIC, "subscribe", "guess", "12345")
    with pytest.raises(WhatsAppRefused) as missing:
        await soul.whatsapp_agent.verify(f"{T}.guessed", "subscribe", "verify-me", "1")
    assert missing.value.status == 404


async def test_unsigned_calls_are_refused(soul):  # noqa: F811
    await _deploy(soul)
    with pytest.raises(WhatsAppRefused) as refused:
        await soul.whatsapp_agent.receive(PUBLIC, _body("hi"), "sha256=00")
    assert refused.value.status == 403


async def test_a_customer_gets_an_answer_and_the_memory_is_sealed(soul):  # noqa: F811
    sent = await _deploy(soul)
    await soul.site_agent.knowledge.save(T, TEMPLATE, "Hours", "Open Sunday to Thursday, 9 to 17.")
    assert await _receive(soul, _body("When are you open?")) == 1
    assert sent == [("wa-connection", PHONE, "done")]
    prompt = json.loads(soul.models.requests[-1].content)["messages"][0]["content"]
    assert "Open Sunday to Thursday" in prompt and "Ada" in prompt
    await _receive(soul, _body("And on Friday?", "wamid.2"))
    sent_turns = json.loads(soul.models.requests[-1].content)["messages"][1:]
    assert [t["content"] for t in sent_turns] == ["When are you open?", "done", "And on Friday?"]  # remembered
    customer = await soul.whatsapp_agent.memory.customer(T, PHONE)
    row = await soul.storage.wa_chats.get(T, TEMPLATE, customer)
    assert PHONE.encode() not in row.sealed and b"Friday" not in row.sealed and PHONE not in row.customer
    rows = (await SiteChatLog(soul.storage).run(_context(), {"system": TEMPLATE}))["value"]
    assert rows[0]["messages"] == 2 and PHONE not in json.dumps(rows) and "Friday" not in json.dumps(rows)


async def test_repeats_are_dropped_and_media_gets_the_fixed_reply(soul):  # noqa: F811
    sent = await _deploy(soul)
    await _receive(soul, _body("hi"))
    await _receive(soul, _body("hi"))  # Meta sent it again
    await _receive(soul, _body("", "wamid.photo", kind="image"))
    assert [text for _, _, text in sent] == ["done", MEDIA_REPLY]


async def test_a_handoff_tells_the_team_and_pauses_for_that_customer(soul, monkeypatch):  # noqa: F811
    sent = await _deploy(soul)
    started: list[str] = []

    async def complete(*args, **kwargs) -> dict:
        return {"choices": [{"message": {"content": f"The team will answer you here.\n{PERSON}"}}]}

    async def start(tenant, workflow, run_input, actor):
        started.append(workflow)
        assert run_input["phone"] == f"+{PHONE}" and "a person please" in run_input["transcript"]

    monkeypatch.setattr(soul.whatsapp_agent.site_agent.gateway, "complete", complete)
    monkeypatch.setattr(soul.whatsapp_agent.site_agent.runs, "start", start)
    deployment = (await soul.storage.deployments.list(T))[0]
    deployment.resources["workflows"] = ["whatsapp-agent-handoff"]
    await soul.storage.deployments.save(deployment)
    await _receive(soul, _body("a person please"))
    assert sent[-1][2] == "The team will answer you here." and started == ["whatsapp-agent-handoff"]
    await _receive(soul, _body("hello?", "wamid.2"))
    assert len(sent) == 1  # paused: the team answers
    rows = (await SiteChatLog(soul.storage).run(_context(), {"system": TEMPLATE}))["value"]
    assert rows[0]["outcome"] == "Handed off"


def _context():
    from app.engine.actions import ActionContext

    return ActionContext(T, "", "dashboard", None, None)
