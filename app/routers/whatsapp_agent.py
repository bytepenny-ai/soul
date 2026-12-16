"""The WhatsApp chat agent (whatsapp/).
/api/whatsapp/{public_id}: Meta's webhook calls via Soul Cloud; refused for tenant calls. /api/whatsapp-agent:
admins set the App Secret, see webhook details, edit knowledge and try it."""

import base64
import binascii

from fastapi import APIRouter, Depends, HTTPException, Query

from app.routers.deps import runtime
from app.routers.site_chat import knowledge_of, refused
from app.runtime import SoulRuntime
from app.schemas.sitechat import ImportIn, KnowledgeOut, SectionIn
from app.schemas.whatsapp import AppSecretIn, SetupOut, TryIn, TryOut, VerifyOut, WebhookIn, WebhookOut
from app.security import current_tenant, require_admin_caller, require_platform, require_token
from app.sitechat.agent import SiteAgent, SiteChatRefused
from app.sitechat.knowledge import KnowledgeError
from app.whatsapp.agent import TEMPLATE, WhatsAppRefused

public = APIRouter(
    prefix="/api/whatsapp", dependencies=[Depends(require_token), Depends(require_platform)], tags=["whatsapp agent"]
)
admin = APIRouter(
    prefix="/api/whatsapp-agent",
    dependencies=[Depends(require_token), Depends(require_admin_caller)],
    tags=["whatsapp agent"],
)


@public.get("/{public_id}/verify", response_model=VerifyOut)
async def verify(
    public_id: str,
    mode: str = Query("", max_length=40),
    token: str = Query("", max_length=200),
    challenge: str = Query("", max_length=200),
    soul: SoulRuntime = Depends(runtime),
) -> VerifyOut:
    try:
        return VerifyOut(challenge=await soul.whatsapp_agent.verify(public_id, mode, token, challenge))
    except WhatsAppRefused as error:
        raise refused(error) from error


@public.post("/{public_id}", response_model=WebhookOut)
async def receive(public_id: str, body: WebhookIn, soul: SoulRuntime = Depends(runtime)) -> WebhookOut:
    try:
        raw = base64.b64decode(body.body, validate=True)
        return WebhookOut(taken=await soul.whatsapp_agent.receive(public_id, raw, body.signature))
    except binascii.Error as error:
        raise HTTPException(status_code=400, detail="The body isn't base64") from error
    except WhatsAppRefused as error:
        raise refused(error) from error


async def _setup(soul: SoulRuntime, tenant: str) -> SetupOut:
    found = next((d for d in await soul.storage.deployments.list(tenant) if d.template == TEMPLATE), None)
    has_secret = bool(await soul.whatsapp_agent.secrets.get(tenant, TEMPLATE)) if found else False
    resources = found.resources if found else {}
    return SetupOut(
        public_id=resources.get("public_id"), verify_token=resources.get("verify_token"), has_app_secret=has_secret
    )


@admin.get("/setup", response_model=SetupOut)
async def setup(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> SetupOut:
    return await _setup(soul, tenant)


@admin.put("/app-secret", response_model=SetupOut)
async def app_secret(
    body: AppSecretIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> SetupOut:
    await soul.whatsapp_agent.secrets.save(tenant, TEMPLATE, body.secret)
    return await _setup(soul, tenant)


@admin.get("/knowledge", response_model=KnowledgeOut)
async def knowledge(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> KnowledgeOut:
    return await knowledge_of(soul, tenant, TEMPLATE)


@admin.post("/knowledge", response_model=KnowledgeOut)
async def save_section(
    body: SectionIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> KnowledgeOut:
    try:
        await soul.site_agent.knowledge.save(tenant, TEMPLATE, body.title, body.text, id=body.id)
    except KnowledgeError as error:
        raise refused(error) from error
    return await knowledge_of(soul, tenant, TEMPLATE)


@admin.post("/knowledge/import", response_model=KnowledgeOut)
async def import_page(
    body: ImportIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> KnowledgeOut:
    try:
        await soul.site_agent.knowledge.import_page(tenant, TEMPLATE, body.url)
    except KnowledgeError as error:
        raise refused(error) from error
    return await knowledge_of(soul, tenant, TEMPLATE)


@admin.delete("/knowledge/{section_id}", response_model=KnowledgeOut)
async def delete_section(
    section_id: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> KnowledgeOut:
    await soul.site_agent.knowledge.delete(tenant, TEMPLATE, section_id)
    return await knowledge_of(soul, tenant, TEMPLATE)


@admin.post("/try", response_model=TryOut)
async def try_it(body: TryIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> TryOut:
    """The dashboard preview: the same agent without WhatsApp (nothing sent)."""
    found = await _setup(soul, tenant)
    try:
        site = await soul.whatsapp_agent.system(found.public_id or "")
        turns = SiteAgent.turns(body.messages)
        reply, person = await soul.whatsapp_agent.reply(site, body.conversation, turns)
        return TryOut(reply=reply, handed_off=person)
    except (WhatsAppRefused, SiteChatRefused) as error:
        raise refused(error) from error
