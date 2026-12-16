"""Soul Cloud's model offers in SQL: the platform's list, no tenant."""

from sqlalchemy import delete, insert, select

from app.domain.gateway import ModelOffer
from app.storage import ports_gateway
from app.storage.sql import platform_tables as t
from app.storage.sql.database import SqlDatabase


class SqlOfferStore(ports_gateway.OfferStore):
    def __init__(self, db: SqlDatabase) -> None:
        self.db = db

    async def all(self) -> list[ModelOffer]:
        table = t.model_offers
        async with self.db.transaction() as c:
            rows = (await c.execute(select(table).order_by(table.c.connection_id, table.c.model))).mappings().all()
        return [ModelOffer(**row) for row in rows]

    async def get(self, offer_id: str) -> ModelOffer | None:
        return next((o for o in await self.all() if o.id == offer_id), None)

    async def for_key(self, connection_id: str, model: str) -> ModelOffer | None:
        table = t.model_offers
        query = select(table).where(table.c.connection_id == connection_id, table.c.model == model)
        async with self.db.transaction() as c:
            row = (await c.execute(query)).mappings().first()
        return ModelOffer(**row) if row else None

    async def save(self, offer: ModelOffer) -> None:
        table = t.model_offers
        async with self.db.transaction() as c:
            await c.execute(delete(table).where(table.c.id == offer.id))
            await c.execute(insert(table).values(**vars(offer)))

    async def delete(self, offer_id: str) -> bool:
        table = t.model_offers
        async with self.db.transaction() as c:
            return (await c.execute(delete(table).where(table.c.id == offer_id))).rowcount > 0
