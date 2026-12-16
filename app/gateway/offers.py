"""Soul Cloud's model offers: models organizations may use on platform provider keys, prices, and new organizations'
starting routes (one per provider, from default offers)."""

from app.domain.gateway import ModelOffer, ModelRoute
from app.domain.records import DEFAULT_TENANT_ID
from app.gateway.provider_types import PROVIDER_TYPES
from app.storage.ports import Storage

KEY_CONNECTOR = "ai_provider"


class OfferCatalog:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def platform_keys(self) -> dict[str, dict]:
        """The platform's provider keys by id: {provider, title, kind}; never secrets."""
        keys = {}
        for c in await self.storage.connections.list(DEFAULT_TENANT_ID):
            if c.connector != KEY_CONNECTOR:
                continue
            meta = c.meta or {}
            kind = PROVIDER_TYPES.get(meta.get("provider", ""))
            keys[c.id] = {"provider": meta.get("provider", ""), "title": c.name, "kind": kind.kind if kind else ""}
        return keys

    async def listed(self, tenant_id: str) -> list[dict]:
        """Each offer with its provider; organizations see only usable ones (enabled, on an existing key)."""
        keys = await self.platform_keys()
        shown = []
        for offer in await self.storage.offers.all():
            key = keys.get(offer.connection_id)
            if key is None or (tenant_id != DEFAULT_TENANT_ID and not offer.enabled):
                continue
            about = {"provider": key["provider"], "provider_title": key["title"], "kind": key["kind"]}
            values = (
                vars(offer)
                if tenant_id == DEFAULT_TENANT_ID
                else {
                    k: v
                    for k, v in vars(offer).items()
                    if not k.startswith("cost_")  # organizations never see costs
                }
            )
            shown.append({**values, **about})
        return shown

    async def save(self, offer: ModelOffer) -> ModelOffer:
        """ValueError: not a platform provider key."""
        if offer.connection_id not in await self.platform_keys():
            raise ValueError("That isn't one of the platform's provider keys")
        same = await self.storage.offers.for_key(offer.connection_id, offer.model)
        if same is not None and same.id != offer.id:
            offer.id, offer.created_at = same.id, same.created_at  # one offer per key and model
        await self.storage.offers.save(offer)
        return offer

    async def give_default_routes(self, tenant_id: str) -> list[str]:
        """A new organization's routes: one per default offer, named by route_name or the provider."""
        keys, made = await self.platform_keys(), []
        taken = {r.name for r in await self.storage.gateway.routes(tenant_id)}
        for offer in await self.storage.offers.all():
            key = keys.get(offer.connection_id)
            name = offer.route_name or (key["title"] if key else "")
            if not (offer.is_default and offer.enabled and key and key["kind"]) or name in taken:
                continue
            await self.storage.gateway.save_route(
                ModelRoute(tenant_id, name, key["kind"], "", offer.model, connection_id=offer.connection_id,
                           price_in=offer.price_in, price_out=offer.price_out)
            )  # fmt: skip
            taken.add(name)
            made.append(name)
        return made
