"""/api/gateway/usage: a tenant's AI calls in a period, as totals, over time, by person and by place (admins)."""

from typing import Literal

from fastapi import APIRouter, Depends

from app.routers.deps import runtime
from app.routers.usage_period import UsagePeriod
from app.runtime import SoulRuntime
from app.schemas.gateway import (
    PersonUsageOut,
    RouteUsageOut,
    SourceUsageOut,
    UsageByPersonOut,
    UsageOut,
    UsageOverTimeOut,
    UsagePlaceOut,
    UsagePlacesOut,
    UsagePointOut,
)
from app.schemas.gateway_keys_usage import KeyUsageOut, UsageByKeyOut
from app.security import current_tenant, require_admin_caller, require_token
from app.usecases.usage_keys import UsageKeys
from app.usecases.usage_places import UsagePlaces

router = APIRouter(
    prefix="/api/gateway", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["gateway"]
)


@router.get("/usage", response_model=UsageOut)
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


@router.get("/usage/over-time", response_model=UsageOverTimeOut)
async def usage_over_time(
    by: Literal["hour", "day", "month"] = "day",
    period: UsagePeriod = Depends(),
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> UsageOverTimeOut:
    """The same calls as /usage, over time (the chart of Organization usage)."""
    found = await soul.storage.gateway.usage_over_time(tenant, by, period.since, period.until)
    return UsageOverTimeOut(days=period.days, points=[UsagePointOut.model_validate(p) for p in found])


@router.get("/usage/people", response_model=UsageByPersonOut)
async def usage_by_person(
    period: UsagePeriod = Depends(), soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> UsageByPersonOut:
    """Who the calls were for, besides chats (Soul Cloud counts those per person itself)."""
    found = await soul.storage.gateway.usage_by_person(tenant, period.since, period.until)
    return UsageByPersonOut(days=period.days, people=[PersonUsageOut.model_validate(p) for p in found])


@router.get("/usage/places", response_model=UsagePlacesOut)
async def usage_places(
    period: UsagePeriod = Depends(), soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> UsagePlacesOut:
    """Where the calls came from, each ready system by its title."""
    found = await UsagePlaces(soul.storage, soul.system_teams).of(tenant, period.since, period.until)
    return UsagePlacesOut(days=period.days, places=[UsagePlaceOut.model_validate(vars(p)) for p in found])


@router.get("/usage/keys", response_model=UsageByKeyOut)
async def usage_by_key(
    period: UsagePeriod = Depends(), soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> UsageByKeyOut:
    """What each API key used, the unused ones and those deleted in the last 30 days included."""
    found = await UsageKeys(soul.storage).of(tenant, period.since, period.until)
    return UsageByKeyOut(days=period.days, keys=[KeyUsageOut.model_validate(k) for k in found])
