"""The website chat agent. /api/site-chat/{public_id}: widget calls via Soul Cloud (page Origin in X-Site-Origin).
/api/site-agent: admins edit knowledge, see the widget id and try it."""

from fastapi import APIRouter, Depends, Header, HTTPException

from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.sitechat import (
    ChatIn,
    ChatOut,
    EmbedOut,
    HandoffIn,
    ImportIn,
    KnowledgeOut,
    SectionIn,
    SectionOut,
    WidgetOut,
)
from app.security import current_tenant, require_admin_caller, require_platform, require_token
from app.sitechat.agent import TEMPLATE, SiteChatRefused
from app.sitechat.knowledge import MAX_TOTAL_BYTES, KnowledgeError

public = APIRouter(
    prefix="/api/site-chat", dependencies=[Depends(require_token), Depends(require_platform)], tags=["site chat"]
)
admin = APIRouter(
    prefix="/api/site-agent", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["site chat"]
)


def refused(error: Exception) -> HTTPException:
    """An agent or knowledge refusal as an HTTP error (its status, or 400)."""
    return HTTPException(status_code=getattr(error, "status", 400), detail=str(error))


@public.get("/{public_id}", response_model=WidgetOut)
async def widget(public_id: str, x_site_origin: str = Header(""), soul: SoulRuntime = Depends(runtime)) -> WidgetOut:
    try:
        site = await soul.site_agent.site(public_id, x_site_origin)
    except SiteChatRefused as error:
        raise refused(error) from error
    s = site.settings
    return WidgetOut(
        bot_name=s.get("bot_name") or "Assistant",
        welcome=s.get("welcome") or "",
        language=s.get("language") or "en",
        bot_check_site_key=(s.get("bot_check_site_key") or "") if site.bot_check else "",
    )


@public.post("/{public_id}", response_model=ChatOut)
async def chat(
    public_id: str, body: ChatIn, x_site_origin: str = Header(""), soul: SoulRuntime = Depends(runtime)
) -> ChatOut:
    try:
        site = await soul.site_agent.site(public_id, x_site_origin)
        reply = await soul.site_agent.answer(site, body.conversation, body.page, body.messages, body.bot_token)
        return ChatOut(reply=reply)
    except SiteChatRefused as error:
        raise refused(error) from error


@public.post("/{public_id}/handoff", status_code=204)
async def handoff(
    public_id: str, body: HandoffIn, x_site_origin: str = Header(""), soul: SoulRuntime = Depends(runtime)
) -> None:
    try:
        site = await soul.site_agent.site(public_id, x_site_origin)
        contact = {"name": body.name, "email": body.email, "message": body.message}
        await soul.site_agent.handoff(site, body.conversation, body.page, contact, body.transcript, body.bot_token)
    except SiteChatRefused as error:
        raise refused(error) from error


async def knowledge_of(soul: SoulRuntime, tenant: str, system: str = TEMPLATE) -> KnowledgeOut:
    """A chat agent's sections (the WhatsApp routers reuse it)."""
    sections = await soul.site_agent.knowledge.sections(tenant, system)
    return KnowledgeOut(
        sections=[SectionOut(**vars(s)) for s in sections],
        used_bytes=sum(s.size for s in sections),
        max_bytes=MAX_TOTAL_BYTES,
    )


@admin.get("/knowledge", response_model=KnowledgeOut)
async def knowledge(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> KnowledgeOut:
    return await knowledge_of(soul, tenant)


@admin.post("/knowledge", response_model=KnowledgeOut)
async def save_section(
    body: SectionIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> KnowledgeOut:
    try:
        await soul.site_agent.knowledge.save(tenant, TEMPLATE, body.title, body.text, id=body.id)
    except KnowledgeError as error:
        raise refused(error) from error
    return await knowledge_of(soul, tenant)


@admin.post("/knowledge/import", response_model=KnowledgeOut)
async def import_page(
    body: ImportIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> KnowledgeOut:
    try:
        await soul.site_agent.knowledge.import_page(tenant, TEMPLATE, body.url)
    except KnowledgeError as error:
        raise refused(error) from error
    return await knowledge_of(soul, tenant)


@admin.delete("/knowledge/{section_id}", response_model=KnowledgeOut)
async def delete_section(
    section_id: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> KnowledgeOut:
    await soul.site_agent.knowledge.delete(tenant, TEMPLATE, section_id)
    return await knowledge_of(soul, tenant)


@admin.get("/embed", response_model=EmbedOut)
async def embed(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> EmbedOut:
    found = next((d for d in await soul.storage.deployments.list(tenant) if d.template == TEMPLATE), None)
    return EmbedOut(public_id=found.resources.get("public_id") if found else None)


@admin.post("/try", response_model=ChatOut)
async def try_it(body: ChatIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> ChatOut:
    """The dashboard preview: the same agent, without the website check."""
    found = await embed(soul, tenant)
    try:
        site = await soul.site_agent.site(found.public_id or "", None)
        return ChatOut(reply=await soul.site_agent.answer(site, body.conversation, "", body.messages, preview=True))
    except SiteChatRefused as error:
        raise refused(error) from error
