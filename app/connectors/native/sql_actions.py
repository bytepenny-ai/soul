"""The mysql and postgresql connectors: query (read), execute (write) and tables. :name placeholders are filled from
`params` as bound values."""

from typing import Any

from app.connectors.native.base import NativeAction
from app.connectors.native.sql_drivers import DRIVERS, SqlResult
from app.engine.actions import ActionError

MAX_ROWS = 10000
TABLES = {
    "mysql": "SELECT table_name AS name, table_type AS type FROM information_schema.tables "
    "WHERE table_schema = DATABASE() ORDER BY table_name",
    "postgresql": "SELECT table_name AS name, table_type AS type FROM information_schema.tables "
    "WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY table_schema, table_name",
}


class SqlAction(NativeAction):
    write = False

    async def execute(self, secret: dict, params: dict[str, Any]) -> dict[str, Any]:
        sql, values = self.statement(params)
        if not isinstance(values, dict):
            raise ActionError(f'{self.key}: params must be an object, like {{"id": 5}}')
        limit = min(max(int(params.get("limit") or 1000), 1), MAX_ROWS)
        driver = DRIVERS[self.manifest.driver](secret, self.port(secret), self.spec.timeout_seconds)
        return self.shaped(await driver.run(sql, values, self.write, limit))

    def statement(self, params: dict[str, Any]) -> tuple[str, Any]:
        sql = str(params.get("sql", "")).strip()
        if not sql:
            raise ActionError(f"{self.key} needs: sql")
        return sql, params.get("params") or {}

    def shaped(self, result: SqlResult) -> dict[str, Any]:
        return {"value": result.rows, "count": len(result.rows), "truncated": result.truncated}


class SqlQueryAction(SqlAction):
    pass


class SqlExecuteAction(SqlAction):
    write = True

    def shaped(self, result: SqlResult) -> dict[str, Any]:
        if result.rows or result.truncated:  # e.g. INSERT ... RETURNING
            return super().shaped(result) | {"affected": len(result.rows)}
        return {"affected": result.affected, "value": [], "count": 0, "truncated": False}


class SqlTablesAction(SqlAction):
    def statement(self, params: dict[str, Any]) -> tuple[str, Any]:
        return TABLES[self.manifest.driver], {}


class SqlTestAction(SqlAction):
    """The Test button: signs in and runs SELECT 1."""

    def statement(self, params: dict[str, Any]) -> tuple[str, Any]:
        return "SELECT 1", {}

    def shaped(self, result: SqlResult) -> dict[str, Any]:
        return {"value": "the database answered"}


SQL_ACTIONS: dict[str, type[SqlAction]] = {
    "query": SqlQueryAction,
    "execute": SqlExecuteAction,
    "tables": SqlTablesAction,
    "test": SqlTestAction,
}
