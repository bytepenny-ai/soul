"""/api/triggers (token): create, list, pause, delete. /hooks/{id}/{token} (open): webhooks; the path token is the
webhook's own secret."""

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from app.engine.actions import ActionError
from app.engine.flow_control import Rate, RateLimited
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.triggers import TriggerCreatedOut, TriggerIn, TriggerOut, TriggerUpdateIn, WebhookAcceptedOut
from app.security import current_actor, current_tenant, require_builder_caller, require_token
from app.services.trigger_service import TriggerNotFound

router = APIRouter(
    prefix="/api/triggers", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["triggers"]
)
hooks = APIRouter(tags=["webhooks"])

MAX_BODY_BYTES = 1_000_000
WEBHOOK_RATE = Rate(120, 60)  # per trigger


@router.post("", response_model=TriggerCreatedOut, status_code=201)
async def create_trigger(
    body: TriggerIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> TriggerCreatedOut:
    try:
        trigger, token = await soul.triggers.create(
            tenant, body.workflow, body.kind, body.config, actor, groups=body.groups or None
        )
    except (ValueError, ValidationError, ActionError) as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return TriggerCreatedOut(
        trigger=TriggerOut.of(trigger),
        webhook_path=f"/hooks/{trigger.id}/{token}" if token else None,
    )


@router.get("", response_model=list[TriggerOut])
async def list_triggers(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    return [TriggerOut.of(t) for t in await soul.storage.triggers.list(tenant)]


@router.put("/{trigger_id}", response_model=TriggerOut)
async def update_trigger(
    trigger_id: str,
    body: TriggerUpdateIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> TriggerOut:
    try:
        return TriggerOut.of(
            await soul.triggers.update(tenant, trigger_id, body.workflow, body.config, actor, body.groups)
        )
    except TriggerNotFound as error:
        raise HTTPException(status_code=404, detail="No such trigger") from error
    except (ValueError, ValidationError, ActionError) as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error


@router.post("/{trigger_id}/{state}", response_model=TriggerOut)
async def enable_trigger(
    trigger_id: str,
    state: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> TriggerOut:
    if state not in ("enable", "disable"):
        raise HTTPException(status_code=404, detail="Use enable or disable")
    try:
        return TriggerOut.of(await soul.triggers.set_enabled(tenant, trigger_id, state == "enable", actor))
    except TriggerNotFound as error:
        raise HTTPException(status_code=404, detail="No such trigger") from error


@router.delete("/{trigger_id}", status_code=204)
async def delete_trigger(
    trigger_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> None:
    try:
        await soul.triggers.delete(tenant, trigger_id, actor)
    except TriggerNotFound as error:
        raise HTTPException(status_code=404, detail="No such trigger") from error


async def _limited_body(request: Request) -> bytes:
    """The body, refused (413) past MAX_BODY_BYTES, by stated length or while reading."""
    stated = request.headers.get("content-length", "")
    if stated.isdigit() and int(stated) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="The body is too large")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="The body is too large")
    return bytes(raw)


@hooks.post("/hooks/{trigger_id}/{token}", response_model=WebhookAcceptedOut, status_code=202)
async def receive_webhook(
    trigger_id: str, token: str, request: Request, soul: SoulRuntime = Depends(runtime)
) -> WebhookAcceptedOut:
    raw = await _limited_body(request)
    try:
        await soul.limiter.acquire("webhooks", f"hook:{trigger_id[:32]}", WEBHOOK_RATE)
    except RateLimited as limited:
        raise HTTPException(status_code=429, headers={"Retry-After": str(int(limited.wait_seconds))}) from limited
    try:
        body = json.loads(raw) if raw else None
    except ValueError:
        body = raw.decode("utf-8", errors="replace")
    payload = {
        "body": body,
        "query": dict(request.query_params),
        "headers": {k: v for k, v in request.headers.items() if k in ("content-type", "user-agent")},
    }
    try:
        run = await soul.triggers.receive_webhook(trigger_id, token, payload)
    except TriggerNotFound as error:
        raise HTTPException(status_code=404, detail="Not found") from error
    return WebhookAcceptedOut(run_id=run.id)
