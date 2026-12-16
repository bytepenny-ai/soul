"""/api/gateway/offers: Soul Cloud's model offers. Tenant admins read usable ones; only the platform changes them."""

from fastapi import APIRouter, Depends, HTTPException

from app.domain.gateway import ModelOffer
from app.domain.records import DEFAULT_TENANT_ID, AuditEvent
from app.gateway.offers import OfferCatalog
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.gateway import OfferIn, OfferOut
from app.security import current_actor, current_tenant, require_admin_caller, require_platform, require_token

router = APIRouter(
    prefix="/api/gateway/offers", dependencies=[Depends(require_token), Depends(require_admin_caller)], tags=["gateway"]
)
PLATFORM = [Depends(require_platform)]


def _values(body: OfferIn) -> dict:
    """An offer's fields; cached-input price defaults to a tenth of the input price."""
    values = body.model_dump()
    if values["price_cached"] is None:
        values["price_cached"] = round(values["price_in"] / 10, 6)
    return values


@router.get("", response_model=list[OfferOut])
async def offers(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> list[OfferOut]:
    return [OfferOut(**o) for o in await OfferCatalog(soul.storage).listed(tenant)]


async def _saved(soul: SoulRuntime, offer: ModelOffer, actor: str) -> list[OfferOut]:
    catalog = OfferCatalog(soul.storage)
    try:
        await catalog.save(offer)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    detail = {"model": offer.model, "price_in": offer.price_in, "price_out": offer.price_out, "enabled": offer.enabled}
    await soul.storage.audit.append(AuditEvent(DEFAULT_TENANT_ID, actor, "offer.save", target=offer.id, detail=detail))
    return [OfferOut(**o) for o in await catalog.listed(DEFAULT_TENANT_ID)]


@router.post("", response_model=list[OfferOut], dependencies=PLATFORM)
async def add_offer(
    body: OfferIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> list[OfferOut]:
    return await _saved(soul, ModelOffer(**_values(body)), actor)


@router.put("/{offer_id}", response_model=list[OfferOut], dependencies=PLATFORM)
async def change_offer(
    offer_id: str, body: OfferIn, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)
) -> list[OfferOut]:
    found = await soul.storage.offers.get(offer_id)
    if found is None:
        raise HTTPException(status_code=404, detail="No such offer")
    return await _saved(soul, ModelOffer(**_values(body), id=found.id, created_at=found.created_at), actor)


@router.delete("/{offer_id}", status_code=204, dependencies=PLATFORM)
async def remove_offer(offer_id: str, soul: SoulRuntime = Depends(runtime), actor: str = Depends(current_actor)):
    if not await soul.storage.offers.delete(offer_id):
        raise HTTPException(status_code=404, detail="No such offer")
    await soul.storage.audit.append(AuditEvent(DEFAULT_TENANT_ID, actor, "offer.delete", target=offer_id))
