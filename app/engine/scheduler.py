"""Fires schedule and poll triggers in every worker process; claim_due makes each due trigger fire once."""

import asyncio
import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from app.domain.ids import utcnow
from app.domain.triggers import SEEN_IDS_KEPT, PollConfig, ScheduleConfig, Trigger
from app.engine.actions import ActionContext, ActionError, ActionRegistry, SecretSource
from app.engine.flow_control import RateLimited, RateLimiter
from app.services.refusal_audit import REFUSALS
from app.services.run_service import RunService
from app.storage.ports import Storage
from app.templating import Template, TemplateError
from app.vault.key_store import VaultSealedError

logger = logging.getLogger("soul.scheduler")
TICK_SECONDS = 5
HOLD_SECONDS = 300  # a claim's hold, longer than any poll


class TriggerScheduler:
    def __init__(
        self,
        storage: Storage,
        runs: RunService,
        actions: ActionRegistry,
        secrets: SecretSource,
        limiter: RateLimiter | None = None,
        ready: Callable[[], bool] = lambda: True,
    ) -> None:
        self.storage = storage
        self.runs = runs
        self.actions = actions
        self.secrets = secrets
        self.limiter = limiter
        self.ready = ready  # False while sealed: unsealed nodes fire
        self._stopping = asyncio.Event()

    async def run_forever(self) -> None:
        while not self._stopping.is_set():
            try:
                await self.tick()
            except Exception:
                logger.exception("Firing triggers failed")
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=TICK_SECONDS)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stopping.set()

    async def tick(self) -> int:
        """Fires every due trigger. Returns how many."""
        if not self.ready():
            return 0
        due = await self.storage.triggers.claim_due(utcnow(), limit=50, hold_seconds=HOLD_SECONDS)
        for trigger in due:
            trigger.last_error = None
            try:
                if trigger.kind == "schedule":
                    await self._schedule(trigger)
                else:
                    await self._poll(trigger)
            except (ActionError, TemplateError, VaultSealedError, RateLimited, LookupError) as error:
                trigger.last_error = str(error) or type(error).__name__
                if isinstance(error, ActionError) and trigger.kind == "poll":
                    config = trigger.parsed()
                    await REFUSALS.service(
                        self.storage,
                        trigger.tenant_id,
                        config.use,
                        error.status,
                        config.connection,
                        f"trigger {trigger.id}",
                        trigger=trigger.id,
                        workflow=trigger.workflow_name,
                    )
                if trigger.kind == "poll":
                    trigger.next_run_at = utcnow() + timedelta(minutes=trigger.parsed().every_minutes)
            trigger.updated_at = utcnow()
            await self.storage.triggers.save(trigger)
        return len(due)

    async def _schedule(self, trigger: Trigger) -> None:
        config: ScheduleConfig = trigger.parsed()
        now = utcnow()
        await self.runs.start(
            trigger.tenant_id,
            trigger.workflow_name,
            {**config.input, "scheduled_at": now.isoformat()},
            self._actor(trigger),
            started_by=trigger.owner_id,
            groups=trigger.groups,
        )
        trigger.next_run_at = config.next_after(now)

    async def _poll(self, trigger: Trigger) -> None:
        config: PollConfig = trigger.parsed()
        trigger.next_run_at = utcnow() + timedelta(minutes=config.every_minutes)
        context = ActionContext(
            trigger.tenant_id,
            f"poll-{trigger.id}",
            "poll",
            config.connection,
            self.secrets,
            self.limiter,
            trigger.owner_id,
        )
        output = await self.actions.get(config.use).run(context, Template.render(config.with_, {"input": {}}))
        items = self._items(output, config.items_path)
        seen: list = trigger.state.get("seen", [])
        first = not trigger.state.get("polled")
        new = [item for item in items if self._id(item, config.id_field) not in seen]
        if not first or config.fire_on_first:
            for item in reversed(new):  # services list newest first; start oldest
                await self.runs.start(
                    trigger.tenant_id,
                    trigger.workflow_name,
                    {**config.input, "item": item},
                    self._actor(trigger),
                    started_by=trigger.owner_id,
                    groups=trigger.groups,
                )
        ids = [self._id(item, config.id_field) for item in items]
        trigger.state = {"polled": True, "seen": (ids + [i for i in seen if i not in ids])[:SEEN_IDS_KEPT]}

    @staticmethod
    def _items(output: dict, path: str) -> list:
        value: Any = output.get("value", output.get("body", output)) if isinstance(output, dict) else output
        if path:
            value = Template.lookup(path, value if isinstance(value, dict) else {"_": value})
        if not isinstance(value, list):
            raise ActionError(f"The poll's answer at {path or 'the top'} isn't a list")
        return value

    @staticmethod
    def _id(item: Any, field: str) -> str:
        if not isinstance(item, dict) or field not in item:
            raise ActionError(f"An item has no {field!r} to tell it apart")
        return str(item[field])

    @staticmethod
    def _actor(trigger: Trigger) -> str:
        return f"trigger:{trigger.kind}:{trigger.id}"
