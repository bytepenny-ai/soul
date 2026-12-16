"""Saves a row: update if present, else insert. Rows written by parallel steps are looked up with a plain SELECT
first, since a MySQL UPDATE of a missing row gap-locks and concurrent INSERTs then deadlock."""

from typing import Any

from sqlalchemy import ColumnElement, Table, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection


async def save_row(c: AsyncConnection, table: Table, where: ColumnElement[bool], values: dict[str, Any]) -> None:
    found = (await c.execute(select(1).select_from(table).where(where).limit(1))).first()
    if found is None:
        await c.execute(insert(table).values(**values))
    else:
        await c.execute(update(table).where(where).values(**values))
