"""The AI gateway's HTTP side. /v1/* is OpenAI-compatible and takes gateway keys; /api/gateway/* is the admin side
(routes, keys, usage). Streams pass through as server-sent events."""

import secrets
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.domain.caller import Caller
from app.domain.gateway import GatewayKey, ModelRoute
from app.domain.records import DEFAULT_TENANT_ID, AuditEvent
from app.gateway.gateway import AIGateway, GatewayRefused
from app.gateway.key_models import KeyModels
from app.routers.deps import runtime
from app.routers.usage_period import UsagePeriod
from app.runtime import SoulRuntime
from app.schemas.gateway import (
    KeyCreatedOut,
    KeyIn,
    KeyOut,
    KeyUpdateIn,
    RouteIn,
    RouteOut,
    RouteUsageOut,
    SourceUsageOut,
    UsageOut,
    UsageOverTimeOut,
    UsagePointOut,
)
from app.security import current_actor, current_tenant, require_admin_caller, require_token


def new_key_value() -> str:
    """A gateway key's value: shown once, only its hash is kept."""
    return "soul-" + secrets.token_urlsafe(32)


v1 = APIRouter(prefix="/v1", tags=["gateway"])
admin = APIRouter(
    prefix="/api/gateway", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["gateway"]
)


def _openai_error(error: GatewayRefused) -> JSONResponse:
    return JSONResponse(status_code=error.status, content={"error": {"message": str(error), "type": "soul_gateway"}})


async def _key(soul: SoulRuntime, authorization: str) -> GatewayKey:
    return await soul.gateway.authenticate(authorization.removeprefix("Bearer ").strip())


@v1.post("/chat/completions", response_class=JSONResponse)
async def chat_completions(request: Request, soul: SoulRuntime = Depends(runtime), authorization: str = Header("")):
    try:
        key = await _key(soul, authorization)
        body = await request.json()
        sticky = request.headers.get("x-session-id") or body.get("user")  # keeps a conversation on one node
        if body.get("stream"):
            chunks = await soul.gateway.stream(key.tenant_id, key, body, sticky)
            return StreamingResponse(chunks, media_type="text/event-stream")
        return JSONResponse(await soul.gateway.complete(key.tenant_id, key, body, sticky))
    except GatewayRefused as error:
        return _openai_error(error)
    except ValueError:
        return _openai_error(GatewayRefused(400, "The body must be JSON"))


@v1.get("/models", response_class=JSONResponse)
async def models(soul: SoulRuntime = Depends(runtime), authorization: str = Header("")):
    try:
        key = await _key(soul, authorization)
    except GatewayRefused as error:
        return _openai_error(error)
    return await KeyModels(soul.storage, soul.gateway.picker).list(key)


@admin.get("/routes", response_model=list[RouteOut])
async def list_routes(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    """The tenant's routes. Soul Cloud: routes on platform keys show the offer's price."""
    called = await soul.gateway.picker.called_routes(tenant)
    return [RouteOut.model_validate({**vars(r), "platform_key": r.key_owner != tenant}) for r in called.values()]


@admin.post("/routes", response_model=RouteOut)
async def save_route(body: RouteIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    """Soul Cloud: a route on a key the organization doesn't own must use an offered model."""
    if tenant != DEFAULT_TENANT_ID and body.connection_id:
        own = await soul.storage.connections.get(tenant, body.connection_id)
        offer = None if own else await soul.storage.offers.for_key(body.connection_id, body.model)
        if own is None and (offer is None or not offer.enabled):
            raise HTTPException(status_code=400, detail="That provider doesn't offer this model")
    route = ModelRoute(tenant_id=tenant, **body.model_dump(exclude={"settings"}))
    route.settings = body.settings.model_dump(exclude_none=True)
    await soul.storage.gateway.save_route(route)
    return RouteOut.model_validate(vars(route))


@admin.delete("/routes/{name:path}", status_code=204)  # model names may contain slashes
async def delete_route(name: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    if not await soul.storage.gateway.delete_route(tenant, name):
        raise HTTPException(status_code=404, detail="No such route")


@admin.get("/keys", response_model=list[KeyOut])
async def list_keys(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)):
    month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return [
        KeyOut.model_validate(
            {**vars(k), "spent_this_month_usd": await soul.storage.gateway.spent(tenant, month, k.id)}
        )
        for k in await soul.storage.gateway.keys(tenant)
    ]


@admin.post("/keys", response_model=KeyCreatedOut, status_code=201)
async def create_key(
    body: KeyIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    caller: Caller = Depends(require_admin_caller),
):
    """The key belongs to its maker (pAIring sends id and name); no user, no owner."""
    raw = new_key_value()
    owner = {"owner_id": caller.user_id, "owner_name": caller.name if caller.user_id else None}
    key = GatewayKey(tenant_id=tenant, key_hash=AIGateway.hash_key(raw), **owner, **body.model_dump())
    await soul.storage.gateway.save_key(key)
    actor = caller.name or "api"
    await soul.storage.audit.append(
        AuditEvent(tenant, actor, "gateway_key.create", target=key.id, detail={"name": key.name})
    )
    return KeyCreatedOut(key=KeyOut.model_validate(vars(key)), secret=raw)


@admin.post("/keys/by-owner/{owner_id}/disable", response_model=dict)
async def disable_keys_of(
    owner_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> dict:
    """Switches off all of a user's keys (left or disabled). Switching back on is the admin's choice."""
    changed = 0
    for key in await soul.storage.gateway.keys(tenant):
        if key.owner_id == owner_id and key.enabled:
            key.enabled = False
            await soul.storage.gateway.save_key(key)
            await soul.storage.audit.append(AuditEvent(tenant, actor, "gateway_key.owner_disabled", target=key.id))
            changed += 1
    return {"changed": changed}


@admin.delete("/keys/by-owner/{owner_id}", response_model=dict)
async def delete_keys_of(
    owner_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> dict:
    """Deletes all of a user's keys (account deleted)."""
    removed = 0
    for key in await soul.storage.gateway.keys(tenant):
        if key.owner_id == owner_id and await soul.storage.gateway.delete_key(tenant, key.id):
            await soul.storage.audit.append(AuditEvent(tenant, actor, "gateway_key.owner_deleted", target=key.id))
            removed += 1
    return {"changed": removed}


@admin.put("/keys/{key_id}", response_model=KeyOut)
async def update_key(
    key_id: str,
    body: KeyUpdateIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> KeyOut:
    """Name, routes, budget, rate and on/off. The value changes only via new-value."""
    key = next((k for k in await soul.storage.gateway.keys(tenant) if k.id == key_id), None)
    if key is None:
        raise HTTPException(status_code=404, detail="No such key")
    key.name, key.routes, key.enabled = body.name, body.routes, body.enabled
    key.monthly_budget_usd, key.requests_per_minute = body.monthly_budget_usd, body.requests_per_minute
    key.local_only, key.workflows = body.local_only, body.workflows
    await soul.storage.gateway.save_key(key)
    detail = {"name": key.name, "enabled": key.enabled}
    await soul.storage.audit.append(AuditEvent(tenant, actor, "gateway_key.update", target=key.id, detail=detail))
    return KeyOut.model_validate(vars(key))


@admin.post("/keys/{key_id}/new-value", response_model=KeyCreatedOut)
async def new_key_value_for(
    key_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> KeyCreatedOut:
    """Replaces a key's value (e.g. leaked): the old one stops at once; everything else stays."""
    key = next((k for k in await soul.storage.gateway.keys(tenant) if k.id == key_id), None)
    if key is None:
        raise HTTPException(status_code=404, detail="No such key")
    raw = new_key_value()
    key.key_hash = AIGateway.hash_key(raw)
    await soul.storage.gateway.save_key(key)
    await soul.storage.audit.append(AuditEvent(tenant, actor, "gateway_key.new_value", target=key.id))
    return KeyCreatedOut(key=KeyOut.model_validate(vars(key)), secret=raw)


@admin.delete("/keys/{key_id}", status_code=204)
async def delete_key(
    key_id: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
):
    if not await soul.storage.gateway.delete_key(tenant, key_id):
        raise HTTPException(status_code=404, detail="No such key")
    await soul.storage.audit.append(AuditEvent(tenant, actor, "gateway_key.delete", target=key_id))


@admin.get("/usage", response_model=UsageOut)
async def usage(
    period: UsagePeriod = Depends(),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> UsageOut:
    since, until = period.since, period.until
    routes = [RouteUsageOut.model_validate(r) for r in await soul.storage.gateway.usage_by_route(tenant, since, until)]
    sources = [
        SourceUsageOut.model_validate(r) for r in await soul.storage.gateway.usage_by_source(tenant, since, until)
    ]
    return UsageOut(days=period.days, total_usd=sum(r.cost_usd for r in routes), routes=routes, sources=sources)


@admin.get("/usage/over-time", response_model=UsageOverTimeOut)
async def usage_over_time(
    by: Literal["hour", "day", "month"] = "day",
    period: UsagePeriod = Depends(),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> UsageOverTimeOut:
    """The same calls as /usage, over time (the chart of Organization usage)."""
    found = await soul.storage.gateway.usage_over_time(tenant, by, period.since, period.until)
    return UsageOverTimeOut(days=period.days, points=[UsagePointOut.model_validate(p) for p in found])
