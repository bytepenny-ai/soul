"""A user's own automations: one action on a service they connected, by hand or on a schedule, as that user. Each is a
one-step workflow ("connection": "@me") marked personal_owner, hidden from builders."""

import json
import re
import secrets
from typing import Any

from app.connectors.catalog import ConnectorCatalog
from app.connectors.manifest import ParamSpec
from app.domain.caller import Caller
from app.domain.records import Connection, WorkflowVersion
from app.domain.runs import Run
from app.schemas.personal import (
    PersonalActionOut,
    PersonalIn,
    PersonalOut,
    PersonalParamOut,
    PersonalScheduleOut,
    PersonalServiceOut,
    PersonalThenOut,
)
from app.services.run_service import RunService
from app.services.trigger_service import TriggerService
from app.storage.ports import Storage

MAX_PER_USER = 10
RESULT = "{{ steps.step.output }}"  # first action's result as the second's input
TEMPLATE = re.compile(r"\{\{|\{%|\{#")


class PersonalError(ValueError):
    """Something the user can fix; shown as is."""


class PersonalAutomations:
    def __init__(
        self, storage: Storage, catalog: ConnectorCatalog, workflows, triggers: TriggerService, runs: RunService
    ) -> None:
        self.storage = storage
        self.catalog = catalog
        self.workflows = workflows
        self.triggers = triggers
        self.runs = runs

    async def _connected(self, tenant_id: str, user_id: str) -> set[str]:
        found: list[Connection] = await self.storage.connections.list(tenant_id)
        return {c.connector for c in found if c.owner_id == user_id and c.status == "active"}

    async def services(self, tenant_id: str, user_id: str) -> list[PersonalServiceOut]:
        """The services the user connected, with their actions."""
        shown = []
        for connector in sorted(await self._connected(tenant_id, user_id)):
            manifest = self.catalog.manifests.get(connector)
            if manifest is None:
                continue
            actions = [
                PersonalActionOut(
                    name=name, title=spec.title, description=spec.description,
                    params=[PersonalParamOut(name=n, type=p.type, required=p.required, default=p.default,
                                             description=p.description) for n, p in spec.params.items()],
                )
                for name, spec in manifest.actions.items()
            ]  # fmt: skip
            shown.append(PersonalServiceOut(connector=connector, title=manifest.title, actions=actions))
        return shown

    async def _mine(self, tenant_id: str, user_id: str) -> list[WorkflowVersion]:
        found = await self.storage.workflows.list_latest(tenant_id)
        return sorted((v for v in found if v.definition.get("personal_owner") == user_id), key=lambda v: v.created_at)

    async def list(self, tenant_id: str, user_id: str) -> list[PersonalOut]:
        schedules = {t.workflow_name: t for t in await self.storage.triggers.list(tenant_id) if t.owner_id == user_id}
        return [self._out(v, schedules.get(v.workflow_name)) for v in await self._mine(tenant_id, user_id)]

    def _action(self, connector: str, action: str):
        manifest = self.catalog.manifests.get(connector)
        return manifest.actions.get(action) if manifest else None

    def _out(self, version: WorkflowVersion, trigger) -> PersonalOut:
        steps = version.definition["steps"]
        connector, action = steps[0]["use"].split(".", 1)
        spec = self._action(connector, action)
        schedule = None
        if trigger is not None:
            schedule = PersonalScheduleOut(
                id=trigger.id, cron=trigger.config.get("cron", ""), timezone=trigger.config.get("timezone", "UTC"),
                next_run_at=trigger.next_run_at, last_error=trigger.last_error,
            )  # fmt: skip
        then = None
        if len(steps) > 1:
            then_connector, then_action = steps[1]["use"].split(".", 1)
            given = steps[1].get("with", {})
            result_in = {k: self._prefix(v) for k, v in given.items() if self._uses_result(v)}
            then_spec = self._action(then_connector, then_action)
            then = PersonalThenOut(
                connector=then_connector,
                action=then_action,
                action_title=then_spec.title if then_spec else then_action,
                params={k: v for k, v in given.items() if k not in result_in},
                result_in=result_in,
            )
        return PersonalOut(
            name=version.workflow_name, title=version.definition.get("title") or version.workflow_name,
            connector=connector, action=action, action_title=spec.title if spec else action,
            params=steps[0].get("with", {}), then=then, schedule=schedule, created_at=version.created_at,
        )  # fmt: skip

    @staticmethod
    def _uses_result(value: Any) -> bool:
        return value == {"$json": RESULT} or value == RESULT or (isinstance(value, str) and value.endswith(RESULT))

    @staticmethod
    def _prefix(value: Any) -> str:
        return value[: -len(RESULT)] if isinstance(value, str) else ""

    async def _definition(self, tenant_id: str, user_id: str, body: PersonalIn) -> dict:
        """The checked one- or two-step workflow from the user's form."""
        connected = await self._connected(tenant_id, user_id)
        steps = [{"id": "step", "use": "", "connection": "@me", "with": {}}]
        wanted = [(steps[0], body.connector, body.action, body.params, {})]
        if body.then is not None:
            then = {"id": "then", "use": "", "connection": "@me", "with": {}}
            steps.append(then)
            wanted.append((then, body.then.connector, body.then.action, body.then.params, body.then.result_in))
        for step, connector, action, params, result_in in wanted:
            if connector not in connected:
                raise PersonalError("Connect your own account to that service first (My connectors).")
            spec = self._action(connector, action)
            if spec is None:
                raise PersonalError("That service has no such action.")
            step["use"] = f"{connector}.{action}"
            step["with"] = self._params(spec.params, params, set(result_in))
            for name, prefix in result_in.items():
                if TEMPLATE.search(prefix):
                    raise PersonalError(f"{name} can't contain template marks like {{{{ }}}}.")
                if name not in spec.params:
                    raise PersonalError(f"Unknown field: {name}")
                kind = spec.params[name].type
                step["with"][name] = (
                    RESULT if kind in ("object", "array") else (prefix + RESULT if prefix else {"$json": RESULT})
                )
        return {"title": body.title.strip(), "personal_owner": user_id, "steps": steps}

    async def _save_schedule(self, tenant_id: str, caller: Caller, name: str, body: PersonalIn):
        """Makes the new schedule before removing old ones, so a bad one changes nothing."""
        old = [
            t
            for t in await self.storage.triggers.list(tenant_id)
            if t.workflow_name == name and t.owner_id == caller.user_id
        ]
        trigger = None
        if body.schedule is not None:
            config = {"cron": body.schedule.cron, "timezone": body.schedule.timezone, "input": {}}
            trigger, _ = await self.triggers.create(
                tenant_id, name, "schedule", config, caller.name, owner_id=caller.user_id
            )
        for trigger_old in old:
            await self.triggers.delete(tenant_id, trigger_old.id, caller.name)
        return trigger

    async def create(self, tenant_id: str, caller: Caller, body: PersonalIn) -> PersonalOut:
        mine = await self._mine(tenant_id, caller.user_id)
        if len(mine) >= MAX_PER_USER:
            raise PersonalError(f"You can keep {MAX_PER_USER} automations. Delete one to add another.")
        definition = await self._definition(tenant_id, caller.user_id, body)
        slug = re.sub(r"[^a-z0-9]+", "-", body.title.lower()).strip("-")[:30] or "automation"
        name = f"me-{caller.user_id[:8]}-{slug}-{secrets.token_hex(2)}"
        version = await self.workflows.save(tenant_id, name, definition, caller.name)
        try:
            trigger = await self._save_schedule(tenant_id, caller, name, body)
        except ValueError:
            await self.workflows.delete(tenant_id, name, caller.name)
            raise
        return self._out(version, trigger)

    async def update(self, tenant_id: str, caller: Caller, name: str, body: PersonalIn) -> PersonalOut | None:
        """Saves the next version and replaces its schedule. None: not theirs."""
        if await self._owned(tenant_id, caller.user_id, name) is None:
            return None
        definition = await self._definition(tenant_id, caller.user_id, body)
        trigger = await self._save_schedule(tenant_id, caller, name, body)  # a bad schedule changes nothing
        version = await self.workflows.save(tenant_id, name, definition, caller.name)
        return self._out(version, trigger)

    @staticmethod
    def _params(
        specs: dict[str, ParamSpec], given: dict[str, Any], from_result: set[str] = frozenset()
    ) -> dict[str, Any]:
        """The typed values as the action wants them. Templates are refused."""
        unknown = sorted(set(given) - set(specs))
        if unknown:
            raise PersonalError(f"Unknown fields: {', '.join(unknown)}")
        clean: dict[str, Any] = {}
        for name, spec in specs.items():
            value = given.get(name)
            if name in from_result:
                continue  # filled with the first action's result
            if value is None or value == "":
                if spec.required and spec.default is None:
                    raise PersonalError(f"Fill in {name}.")
                continue
            if isinstance(value, str) and TEMPLATE.search(value):
                raise PersonalError(f"{name} can't contain template marks like {{{{ }}}}.")
            try:
                clean[name] = PersonalAutomations._typed(spec, value)
                spec.check(name, clean[name])
            except (ValueError, TypeError) as error:
                raise PersonalError(f"{name}: {error}") from error
        return clean

    @staticmethod
    def _typed(spec: ParamSpec, value: Any) -> Any:
        if spec.type == "integer":
            return int(value)
        if spec.type == "number":
            return float(value)
        if spec.type == "boolean":
            return value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
        if spec.type in ("object", "array"):
            return json.loads(value) if isinstance(value, str) else value
        return str(value)

    async def _owned(self, tenant_id: str, user_id: str, name: str) -> WorkflowVersion | None:
        version = await self.storage.workflows.latest(tenant_id, name)
        return version if version is not None and version.definition.get("personal_owner") == user_id else None

    async def run(self, tenant_id: str, caller: Caller, name: str) -> Run | None:
        if await self._owned(tenant_id, caller.user_id, name) is None:
            return None
        return await self.runs.start(tenant_id, name, {}, caller.name, started_by=caller.user_id)

    async def delete(self, tenant_id: str, caller: Caller, name: str) -> bool:
        if await self._owned(tenant_id, caller.user_id, name) is None:
            return False
        return await self.workflows.delete(tenant_id, name, caller.name)
