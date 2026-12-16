"""A deployed system's dashboard: reads the template's list through an action on the deployment's connection, turns
items into rows, counts tiles and starts button workflows. Nothing is kept here; a short cache spares the service."""

import re
import time
from typing import Any

from app.domain.deployments import Deployment
from app.domain.ids import utcnow
from app.engine.actions import ActionContext, ActionError, ActionRegistry
from app.engine.flow_control import RateLimiter
from app.schemas.dashboard import (
    ActionOut,
    ColumnOut,
    DashboardOut,
    FieldOut,
    HistoryLine,
    RowDetailOut,
    TileOut,
)
from app.services.run_service import RunService
from app.storage.ports import Storage
from app.templating import Template
from app.usecases.catalog import UseCaseCatalog
from app.usecases.dashboard_spec import DashAction, DashboardSpec, DashColumn, DashField
from app.usecases.deploy_service import DeployError
from app.usecases.fill import fill
from app.usecases.manifest import UseCaseTemplate

CACHE_SECONDS = 8
MAX_TEXT = 20_000


class DashboardService:
    def __init__(
        self,
        storage: Storage,
        catalog: UseCaseCatalog,
        actions: ActionRegistry,
        secrets,
        limiter: RateLimiter,
        runs: RunService,
    ) -> None:
        self.storage = storage
        self.catalog = catalog
        self.actions = actions
        self.secrets = secrets
        self.limiter = limiter
        self.runs = runs
        self._cache: dict[tuple[str, str], tuple[float, list[dict[str, str]]]] = {}

    async def board(self, tenant: str, name: str) -> DashboardOut:
        template, spec, deployment = await self._find(tenant, name)
        rows = await self._rows(tenant, spec, deployment)
        shown = [c for c in spec.columns if c.kind != "hidden"]
        tiles = [self._tile(t, rows) for t in spec.tiles]
        actions = [
            ActionOut(
                **a.model_dump(include={"key", "title", "kind", "on_rows", "requires", "row_action", "confirm"}),
                fields=[self._field(f, deployment) for f in a.fields],
            )
            for a in spec.actions
            if a.workflow in deployment.resources.get("workflows", [])  # opt-in slot buttons only when used
        ]
        limit = spec.source.with_.get("limit")
        return DashboardOut(
            template=name,
            title=template.title,
            columns=[ColumnOut(key=c.key, title=c.title, kind=c.kind) for c in shown],
            id_column=spec.id_column,
            status_column=spec.status_column,
            card_lines=spec.card_lines,
            statuses=spec.statuses,
            tiles=tiles,
            rows=rows,
            actions=actions,
            has_detail=spec.detail is not None,
            refreshed_at=utcnow(),
            truncated=bool(limit) and len(rows) >= int(limit),
            has_emails=bool(template.emails),
            has_webhook=any(t.kind == "webhook" for t in template.triggers),
            notices=list(dict.fromkeys(r[spec.notice_field] for r in rows if r.get(spec.notice_field)))[:10]
            if spec.notice_field
            else [],
        )

    def _field(self, field: DashField, deployment: Deployment) -> FieldOut:
        """Select choices may name a setting (languages); the first empty choice stays as "automatic", repeats drop."""
        choices: list[str] = []
        for choice in self._filled(field.choices, deployment):
            if choice not in choices and (choice or field.default == ""):
                choices.append(choice)
        return FieldOut(**{**field.model_dump(), "choices": choices})

    @staticmethod
    def _tile(tile, rows: list[dict[str, str]]) -> TileOut:
        counted = [r for r in rows if r.get(tile.column) in tile.values]
        total = None
        if tile.sum:
            total = 0.0
            for row in counted:
                try:
                    total += float(str(row.get(tile.sum, "")).replace(",", "") or 0)
                except ValueError:
                    pass
        return TileOut(title=tile.title, tone=tile.tone, values=tile.values, count=len(counted), total=total)

    async def detail(self, tenant: str, name: str, row_id: str) -> RowDetailOut:
        _, spec, deployment = await self._find(tenant, name)
        row = self._row_of(await self._rows(tenant, spec, deployment), spec, row_id)
        history: list[HistoryLine] = []
        if spec.detail is not None:
            one = spec.detail
            params = Template.render(self._filled(one.with_, deployment), {"row_id": row_id})
            items = await self._call(tenant, deployment, one.use, one.connection, params)
            for item in items:
                if not isinstance(item, dict) or (one.skip_if_true and item.get(one.skip_if_true) is True):
                    continue
                history.append(
                    HistoryLine(
                        who=self._get(item, one.who_field),
                        when=self._get(item, one.when_field),
                        text=self._get(item, one.text_field),
                        id=self._get(item, one.id_field),
                        editable=bool(one.edit_workflow)
                        and bool(one.editable_field)
                        and self._get(item, one.editable_field) in one.editable_values,
                    )
                )
        return RowDetailOut(row=row, history=history)

    async def act(
        self, tenant: str, name: str, action_key: str, row_id: str, form: dict[str, str], actor: str
    ) -> tuple[str, str]:
        """Starts a button's workflow; gives (run id, workflow). Follow with GET runs/<id>."""
        _, spec, deployment = await self._find(tenant, name)
        action = next((a for a in spec.actions if a.key == action_key), None)
        if action is None:
            raise LookupError(action_key)
        if action.workflow not in deployment.resources.get("workflows", []):
            raise DeployError("That workflow isn't part of this deployment")
        missing = [f.label for f in action.fields if f.required and not form.get(f.name, "").strip()]
        if missing:
            raise DeployError(f"Fill in: {', '.join(missing)}")
        if action.row_action:
            if not row_id:
                raise DeployError("Choose a ticket first")
            row = self._row_of(await self._rows(tenant, spec, deployment), spec, row_id)
            self._allowed(action, row, spec)
        given = {f.name: "" for f in action.fields}  # omitted optional fields are empty
        scope = {"row_id": row_id, "form": {**given, **{k: v.strip() for k, v in form.items() if k in given}}}
        run_input = Template.render(action.input, scope)
        run = await self.runs.start(tenant, action.workflow, run_input, actor, groups=deployment.groups)  # teams see it
        self._cache.pop((tenant, name), None)
        return run.id, action.workflow

    async def change_line(
        self, tenant: str, name: str, row_id: str, line_id: str, text: str | None, actor: str
    ) -> tuple[str, str]:
        """Edits (text given) or deletes (text None) a note via the template's workflow. Only editable notes in this
        row's history. Gives (run id, workflow)."""
        _, spec, deployment = await self._find(tenant, name)
        one = spec.detail
        workflow = (one.edit_workflow if text is not None else one.delete_workflow) if one else ""
        if not workflow or workflow not in deployment.resources.get("workflows", []):
            raise DeployError("Notes can't be changed here: deploy this system again to update it")
        if text is not None and not text.strip():
            raise DeployError("Write the note's text")
        line = next((x for x in (await self.detail(tenant, name, row_id)).history if x.id == line_id), None)
        if line is None or not line.editable:
            raise LookupError(line_id)
        given = {"id": row_id, "note_id": line_id}
        given = given if text is None else {**given, "text": text.strip()}
        run = await self.runs.start(tenant, workflow, given, actor, groups=deployment.groups)
        return run.id, workflow

    @staticmethod
    def _allowed(action: DashAction, row: dict[str, str], spec: DashboardSpec) -> None:
        if action.on_rows and row.get(spec.status_column) not in action.on_rows:
            raise DeployError(f"{action.title} isn't available for a ticket that is {row.get(spec.status_column)}")
        empty = [k for k in action.requires if not row.get(k)]
        if empty:
            raise DeployError(f"{action.title} needs: {', '.join(empty)}")

    async def _find(self, tenant: str, name: str) -> tuple[UseCaseTemplate, DashboardSpec, Deployment]:
        template = self.catalog.templates.get(name)
        if template is None or template.dashboard is None:
            raise LookupError(name)
        deployment = next((d for d in await self.storage.deployments.list(tenant) if d.template == name), None)
        if deployment is None:
            raise DeployError(f"{template.title} isn't deployed yet")
        return template, template.dashboard, deployment

    def _filled(self, value: Any, deployment: Deployment) -> Any:
        return fill(value, deployment.settings, deployment.resources.get("connections", {}))

    async def _rows(self, tenant: str, spec: DashboardSpec, deployment: Deployment) -> list[dict[str, str]]:
        key = (tenant, deployment.template)
        cached = self._cache.get(key)
        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        source = spec.source
        params = self._filled(source.with_, deployment)
        items = await self._call(tenant, deployment, source.use, source.connection, params)
        rows = [self._row(spec, item) for item in items if isinstance(item, dict)]
        self._cache[key] = (time.monotonic(), rows)
        return rows

    async def _call(self, tenant: str, deployment: Deployment, use: str, slot: str, params: dict[str, Any]) -> list:
        connection = deployment.resources.get("connections", {}).get(slot)
        context = ActionContext(tenant, "dashboard", "dashboard", connection, self.secrets, self.limiter)
        result = await self.actions.get(use).run(context, params)
        value = result.get("value") if isinstance(result, dict) else None
        if not isinstance(value, list):
            raise ActionError(f"{use} did not return a list")
        return value

    def _row(self, spec: DashboardSpec, item: dict[str, Any]) -> dict[str, str]:
        return {c.key: self._value(c, item) for c in spec.columns}

    def _value(self, column: DashColumn, item: dict[str, Any]) -> str:
        value = ""
        if column.label_prefix:
            labels = [str(x) for x in item.get("labels") or []]
            value = next((x[len(column.label_prefix) :] for x in labels if x.startswith(column.label_prefix)), "")
        elif column.regex:
            found = re.search(column.regex, self._get(item, column.field)[:MAX_TEXT], re.MULTILINE)
            value = found.group(1) if found and found.groups() else ""
        elif column.field:
            value = self._get(item, column.field)
        if column.closed_value and item.get("state") == "closed":
            value = column.closed_value
        return value or column.default

    @staticmethod
    def _get(item: dict[str, Any], path: str) -> str:
        """A value by name or dotted path (author.name); missing is empty."""
        value: Any = item
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return "" if value is None else str(value)

    @staticmethod
    def _row_of(rows: list[dict[str, str]], spec: DashboardSpec, row_id: str) -> dict[str, str]:
        found = next((r for r in rows if r.get(spec.id_column) == row_id), None)
        if found is None:
            raise LookupError(row_id)
        return found
