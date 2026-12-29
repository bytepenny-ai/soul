"""GET /v1/models for a gateway key: its callable routes in OpenAI's format, with model, prices and data rule. Never
addresses or keys."""

from app.domain.gateway import GatewayKey, ModelRoute
from app.gateway.route_picker import RoutePicker
from app.storage.ports import Storage


class KeyModels:
    def __init__(self, storage: Storage, picker: RoutePicker) -> None:
        self.storage = storage
        self.picker = picker

    def _allowed(self, key: GatewayKey, route: ModelRoute) -> bool:
        if not route.enabled or (key.routes and route.name not in key.routes):
            return False
        return route.keeps_data_local or not key.local_only

    @staticmethod
    def _entry(route: ModelRoute) -> dict:
        return {
            "id": route.id,  # what an app puts in "model": it stays the same when the route is renamed
            "name": route.name,  # what people see
            "object": "model",
            "created": int(route.created_at.timestamp()),
            "owned_by": "soul",
            "model": route.model,
            "provider": route.provider,
            "price_in_per_million_usd": route.price_in,
            "price_out_per_million_usd": route.price_out,
            "keeps_data_local": route.keeps_data_local,
            "fallbacks": list(route.fallbacks),
        }

    async def list(self, key: GatewayKey) -> dict:
        found = []
        for called in (await self.picker.called_routes(key.tenant_id)).values():  # at its billed price
            if self._allowed(key, called):
                found.append(self._entry(called))
        return {"object": "list", "data": found}
