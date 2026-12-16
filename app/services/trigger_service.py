"""Creating and managing triggers, and receiving webhooks."""

import hashlib
import hmac
import json
import re
import secrets

from pydantic import BaseModel

from app.domain.ids import utcnow
from app.domain.records import AuditEvent
from app.domain.runs import Run
from app.domain.triggers import CONFIGS, PollConfig, ScheduleConfig, Trigger, WorkflowDoneConfig
from app.engine.actions import ActionRegistry
from app.services.run_service import RunNotFound, RunService
from app.storage.ports import Storage

INPUT_REF = re.compile(r"\{\{\s*input\.([A-Za-z0-9_]+)")


class TriggerNotFound(Exception):
    pass


class TriggerService:
    def __init__(self, storage: Storage, runs: RunService, actions: ActionRegistry) -> None:
        self.storage = storage
        self.runs = runs
        self.actions = actions

    async def create(
        self,
        tenant_id: str,
        workflow: str,
        kind: str,
        config: dict,
        actor: str,
        owner_id: str | None = None,
        groups: list[str] | None = None,
    ) -> tuple[Trigger, str]:
        """Returns the trigger and, for a webhook, its token (shown once; only a hash is kept)."""
        if kind not in CONFIGS:
            raise ValueError(f"Unknown trigger kind {kind!r}")
        parsed = CONFIGS[kind].model_validate(config)
        await self._check_workflow(tenant_id, workflow, parsed)
        trigger = Trigger(tenant_id, workflow, kind, parsed.model_dump(by_alias=True), owner_id=owner_id)
        trigger.groups = groups or None
        token = ""
        if isinstance(parsed, ScheduleConfig):
            trigger.next_run_at = parsed.next_after(utcnow())
        elif isinstance(parsed, PollConfig):
            self.actions.get(parsed.use)  # raises for unknown actions
            trigger.next_run_at = utcnow()
        elif isinstance(parsed, WorkflowDoneConfig):
            pass  # fired when the source workflow finishes
        else:
            token = secrets.token_urlsafe(32)
            trigger.secret_hash = hashlib.sha256(token.encode()).hexdigest()
        await self.storage.triggers.save(trigger)
        await self._log(tenant_id, actor, "trigger.create", trigger, {"kind": kind, "workflow": workflow})
        return trigger, token

    async def update(
        self, tenant_id: str, trigger_id: str, workflow: str, config: dict, actor: str, groups: list[str] | None = None
    ) -> Trigger:
        """A new workflow and settings; the kind stays (webhooks keep address and token)."""
        trigger = await self._get(tenant_id, trigger_id)
        parsed = CONFIGS[trigger.kind].model_validate(config)
        await self._check_workflow(tenant_id, workflow, parsed)
        if isinstance(parsed, PollConfig):
            self.actions.get(parsed.use)
        trigger.workflow_name, trigger.config, trigger.updated_at = workflow, parsed.model_dump(by_alias=True), utcnow()
        if isinstance(parsed, ScheduleConfig):
            trigger.next_run_at = parsed.next_after(utcnow())
        elif isinstance(parsed, PollConfig):
            trigger.next_run_at, trigger.state = utcnow(), {}  # a changed poll starts fresh
        trigger.last_error = None
        trigger.groups = groups or None
        await self.storage.triggers.save(trigger)
        await self._log(tenant_id, actor, "trigger.update", trigger, {"workflow": workflow})
        return trigger

    async def _check_workflow(self, tenant_id: str, workflow: str, parsed: BaseModel) -> None:
        """The workflow exists, and a schedule provides every {{ input.<name> }} it reads."""
        version = await self.storage.workflows.latest(tenant_id, workflow)
        if version is None:
            raise ValueError(f"No workflow named {workflow!r}")
        if isinstance(parsed, WorkflowDoneConfig):
            if parsed.source == workflow:
                raise ValueError("A workflow can't start itself: choose another workflow to wait for")
            if await self.storage.workflows.latest(tenant_id, parsed.source) is None:
                raise ValueError(f"No workflow named {parsed.source!r} to wait for")
        if isinstance(parsed, ScheduleConfig):
            reads = dict.fromkeys(INPUT_REF.findall(json.dumps(version.definition)))
            missing = [name for name in reads if name not in parsed.input and name != "scheduled_at"]
            if missing:
                example = json.dumps({name: "..." for name in missing})
                names = ", ".join("{{ input." + name + " }}" for name in missing)
                raise ValueError(f"The workflow reads {names}: add it to Input, like {example}")

    async def set_enabled(self, tenant_id: str, trigger_id: str, enabled: bool, actor: str) -> Trigger:
        trigger = await self._get(tenant_id, trigger_id)
        trigger.enabled, trigger.updated_at = enabled, utcnow()
        if enabled and trigger.kind == "schedule":
            trigger.next_run_at = trigger.parsed().next_after(utcnow())
        await self.storage.triggers.save(trigger)
        await self._log(tenant_id, actor, "trigger.enable" if enabled else "trigger.disable", trigger)
        return trigger

    async def new_webhook_token(self, tenant_id: str, trigger_id: str, actor: str) -> str:
        """A new webhook secret (the old address stops), shown once; only a hash is kept."""
        trigger = await self._get(tenant_id, trigger_id)
        if trigger.kind != "webhook":
            raise ValueError("Only a webhook has an address")
        token = secrets.token_urlsafe(32)
        trigger.secret_hash = hashlib.sha256(token.encode()).hexdigest()
        await self.storage.triggers.save(trigger)
        await self._log(tenant_id, actor, "trigger.new_address", trigger)
        return token

    async def delete(self, tenant_id: str, trigger_id: str, actor: str) -> None:
        trigger = await self._get(tenant_id, trigger_id)
        await self.storage.triggers.delete(tenant_id, trigger_id)
        await self._log(tenant_id, actor, "trigger.delete", trigger)

    async def receive_webhook(self, trigger_id: str, token: str, payload: dict) -> Run:
        """Starts the workflow with the payload. Any mismatch reads "not found", telling callers nothing."""
        trigger = await self.storage.triggers.find(trigger_id)
        if trigger is None or trigger.kind != "webhook" or not trigger.enabled:
            raise TriggerNotFound()
        if not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), trigger.secret_hash):
            raise TriggerNotFound()
        try:
            return await self.runs.start(
                trigger.tenant_id,
                trigger.workflow_name,
                {**trigger.config.get("input", {}), **payload},
                f"trigger:webhook:{trigger.id}",
                groups=trigger.groups,
            )
        except RunNotFound as error:
            raise TriggerNotFound() from error

    async def _get(self, tenant_id: str, trigger_id: str) -> Trigger:
        trigger = await self.storage.triggers.get(tenant_id, trigger_id)
        if trigger is None:
            raise TriggerNotFound()
        return trigger

    async def _log(self, tenant_id: str, actor: str, action: str, trigger: Trigger, detail: dict | None = None) -> None:
        await self.storage.audit.append(AuditEvent(tenant_id, actor, action, target=trigger.id, detail=detail or {}))
