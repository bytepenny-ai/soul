"""One database connection per call (aiomysql, asyncpg). Reads run in a read-only transaction that is always rolled
back; writes commit."""

import base64
import ssl
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import aiomysql
import asyncpg

from app.connectors.native.named_sql import NamedSql
from app.engine.actions import ActionError

CONNECT_SECONDS = 15


@dataclass
class SqlResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False  # more rows than max_rows existed
    affected: int = 0


class Plain:
    """Database values as JSON can hold them."""

    @classmethod
    def of(cls, value: Any) -> Any:
        if isinstance(value, bool | int | float | str) or value is None:
            return value
        if isinstance(value, datetime | date | time):
            return value.isoformat()
        if isinstance(value, Decimal | uuid.UUID | timedelta):
            return str(value)
        if isinstance(value, bytes | bytearray | memoryview):
            return base64.b64encode(bytes(value)).decode("ascii")
        if isinstance(value, dict):
            return {str(k): cls.of(v) for k, v in value.items()}
        if isinstance(value, list | tuple | set | frozenset):
            return [cls.of(v) for v in value]
        return str(value)


class SqlDriver(ABC):
    placeholders: NamedSql

    def __init__(self, secret: dict, port: int, timeout: float) -> None:
        self.secret, self.port, self.timeout = secret, port, timeout

    def _tls(self) -> ssl.SSLContext | None:
        return ssl.create_default_context() if str(self.secret.get("tls", "on")) == "on" else None

    @abstractmethod
    async def run(self, sql: str, values: dict[str, Any], write: bool, max_rows: int) -> SqlResult: ...


class MysqlDriver(SqlDriver):
    placeholders = NamedSql("format")

    async def run(self, sql: str, values: dict[str, Any], write: bool, max_rows: int) -> SqlResult:
        text, args = self.placeholders.convert(sql, values)
        try:
            connection = await aiomysql.connect(
                host=self.secret["host"],
                port=self.port,
                user=self.secret["username"],
                password=self.secret["password"],
                db=self.secret["database"],
                ssl=self._tls(),
                connect_timeout=CONNECT_SECONDS,
                autocommit=False,
            )
        except aiomysql.Error as error:
            raise ActionError(f"Could not sign in to MySQL: {error}") from error
        try:
            async with connection.cursor(aiomysql.DictCursor) as cursor:
                if not write:
                    # the session flag also stops DDL, which READ ONLY alone allows
                    await cursor.execute("SET SESSION transaction_read_only = 1")
                    await cursor.execute(f"SET SESSION max_execution_time = {int(self.timeout * 1000)}")
                    await cursor.execute("START TRANSACTION READ ONLY")
                await cursor.execute(text, args or None)
                if cursor.description:
                    rows = list(await cursor.fetchmany(max_rows + 1))
                    result = SqlResult([Plain.of(r) for r in rows[:max_rows]], len(rows) > max_rows)
                else:
                    result = SqlResult(affected=max(cursor.rowcount, 0))
            await (connection.commit() if write else connection.rollback())
            return result
        except aiomysql.Error as error:
            raise ActionError(f"MySQL refused the statement: {error}") from error
        finally:
            connection.close()


class PostgresDriver(SqlDriver):
    placeholders = NamedSql("dollar")

    async def run(self, sql: str, values: dict[str, Any], write: bool, max_rows: int) -> SqlResult:
        text, args = self.placeholders.convert(sql, values)
        try:
            connection = await asyncpg.connect(
                host=self.secret["host"],
                port=self.port,
                user=self.secret["username"],
                password=self.secret["password"],
                database=self.secret["database"],
                ssl=self._tls() or False,
                timeout=CONNECT_SECONDS,
                command_timeout=self.timeout,
            )
        except (asyncpg.PostgresError, ssl.SSLError) as error:
            raise ActionError(f"Could not sign in to PostgreSQL: {error}") from error
        try:
            async with connection.transaction(readonly=not write):
                statement = await connection.prepare(text)
                if statement.get_attributes():
                    cursor = await statement.cursor(*args)
                    found = await cursor.fetch(max_rows + 1)
                    return SqlResult([Plain.of(dict(r)) for r in found[:max_rows]], len(found) > max_rows)
                status = await connection.execute(text, *args)
                tail = status.rsplit(" ", 1)[-1]
                return SqlResult(affected=int(tail) if tail.isdigit() else 0)
        except (asyncpg.PostgresError, ssl.SSLError) as error:
            raise ActionError(f"PostgreSQL refused the statement: {error}") from error
        finally:
            await connection.close()


DRIVERS: dict[str, type[SqlDriver]] = {"mysql": MysqlDriver, "postgresql": PostgresDriver}
