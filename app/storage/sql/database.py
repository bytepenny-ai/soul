"""The SQL connection: one async engine per process; stores borrow a transaction per operation."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine


class AiomysqlBytesFix:
    """Restores a PyMySQL helper aiomysql 0.3.x still imports (PyMySQL 1.2 replaced it), so bytes can be sent."""

    @staticmethod
    def apply() -> None:
        try:
            import aiomysql.connection as connection
        except ImportError:
            return
        if not callable(getattr(connection, "escape_bytes_prefixed", None)):
            connection.escape_bytes_prefixed = lambda value, mapping=None: f"_binary X'{bytes(value).hex()}'"


class SqlDatabase:
    def __init__(self, url: str, pool_size: int = 20) -> None:
        self.url = url
        self.dialect = url.split("+", 1)[0].split(":", 1)[0]  # "mysql", "sqlite" or "postgresql"
        options: dict = {"pool_pre_ping": True}
        if self.dialect == "mysql":
            options |= {"pool_size": pool_size, "max_overflow": pool_size, "pool_recycle": 1800}
            AiomysqlBytesFix.apply()
        self.engine: AsyncEngine = create_async_engine(url, **options)
        if self.dialect == "sqlite":
            event.listen(self.engine.sync_engine, "connect", self._sqlite_pragmas)

    @staticmethod
    def _sqlite_pragmas(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        """Commits at the end of the block, rolls back on error."""
        async with self.engine.begin() as connection:
            yield connection

    @property
    def sync_url(self) -> str:
        """The same database via a sync driver, for Alembic."""
        return self.url.replace("+aiomysql", "+pymysql").replace("+aiosqlite", "").replace("+asyncpg", "+psycopg")

    async def close(self) -> None:
        await self.engine.dispose()
