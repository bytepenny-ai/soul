"""Deploys a use-case template for a tenant: fills in the form's answers and connections, saves the workflows,
creates the triggers and records what it made. Deploying again replaces the first deploy."""

from app.domain.deployments import Deployment
from app.domain.triggers import CONFIGS
from app.records import BUILTIN, BUILTIN_NAME
from app.schemas.usecases import ChoiceOut, ConnectionChoice, DeployedOut, DeployFormOut, SettingOut, TriggerMade
from app.services.catalog_services import WorkflowService
from app.services.trigger_service import TriggerService
from app.sitechat.public_id import public_ids
from app.storage.ports import Storage
from app.tickets import DRIVERS
from app.usecases.catalog import UseCaseCatalog
from app.usecases.fill import fill
from app.usecases.manifest import SlotSpec, UseCaseTemplate

NOT_USED = "none"  # the "not used" choice


class DeployError(ValueError):
    """Something the person can fix: a missing answer or connection."""


class DeployService:
    def __init__(
        self, storage: Storage, catalog: UseCaseCatalog, workflows: WorkflowService, triggers: TriggerService
    ) -> None:
        self.storage = storage
        self.catalog = catalog
        self.workflows = workflows
        self.triggers = triggers

    def template(self, name: str) -> UseCaseTemplate:
        found = self.catalog.templates.get(name)
        if found is None:
            raise LookupError(name)
        if not found.deployable:
            raise DeployError(f"{found.title} can't be deployed yet")
        return found

    async def form(self, tenant: str, name: str) -> DeployFormOut:
        template = self.template(name)
        current = await self._current(tenant, name)
        slots = [
            ChoiceOut(
                slot=key,
                title=spec.title,
                connections=await self._choices(tenant, spec),
                current=(current.resources.get("connections", {}).get(key) if current else None),
                opt_in=spec.opt_in,
                required=spec.required,
                help=spec.help,
                none_label=spec.none_label,
                connectors=spec.connectors,
            )
            for key, spec in template.slots.items()
        ]
        settings = [
            SettingOut(key=key, **spec.model_dump(exclude={"default_from"})) for key, spec in template.settings.items()
        ]
        values = current.settings if current else {}
        return DeployFormOut(
            template=name,
            title=template.title,
            settings=settings,
            values=values,
            slots=slots,
            deployed=bool(current),
            help=template.deploy_help,
            groups=current.groups if current else [],
        )

    async def deploy(
        self, tenant: str, name: str, answers: dict[str, str], picked: dict[str, str], actor: str
    ) -> DeployedOut:
        """First deploy creates everything. Redeploying updates in place: workflows get a new version,
        unchanged triggers stay (a webhook keeps its address), and only what the template dropped is removed."""
        template = self.template(name)
        connections = await self._connections(tenant, template, picked)
        settings = self._settings(template, answers, connections)
        current = await self._current(tenant, name)
        made: list[str] = []
        chosen = await self._adapters(tenant, template, connections)
        await self._check_target(tenant, template, settings, connections)
        for workflow, definition in template.workflows.items():
            if workflow in self._unused(template, connections):
                continue
            adapted = self.catalog.adapters.apply(definition, chosen)  # steps for the chosen service
            await self.workflows.save(tenant, workflow, fill(adapted, settings, connections), actor)
            made.append(workflow)
        for gone in [w for w in (current.resources.get("workflows", []) if current else []) if w not in made]:
            await self.workflows.delete(tenant, gone, actor)  # with its triggers
        triggers = await self._triggers(tenant, template, current, settings, connections, actor)
        resources = {"workflows": made, "triggers": [t.id for t in triggers], "connections": connections}
        if template.public_chat:  # stable ids: websites and webhooks keep working
            resources.update(public_ids(tenant, name, current))
        record = current or Deployment(tenant, name, settings, resources, actor)
        record.settings, record.resources = settings, resources
        await self.storage.deployments.save(record)
        return DeployedOut(
            id=name,
            template=name,
            title=template.title,
            workflows=made,
            triggers=triggers,
            notes=template.notes,
            updated=current is not None,
        )

    async def _triggers(
        self,
        tenant: str,
        template: UseCaseTemplate,
        current: Deployment | None,
        settings: dict[str, str],
        connections: dict[str, str],
        actor: str,
    ) -> list[TriggerMade]:
        known = set(current.resources.get("triggers", [])) if current else set()
        old = [t for t in await self.storage.triggers.list(tenant) if t.id in known]
        made: list[TriggerMade] = []
        for spec in template.triggers:
            if spec.slot and spec.slot not in connections:
                continue  # its opt-in slot is unused
            config = fill(spec.config, settings, connections)
            match = next((t for t in old if t.workflow_name == spec.workflow and t.kind == spec.kind), None)
            if match is not None:
                old.remove(match)
                if CONFIGS[spec.kind].model_validate(config).model_dump(by_alias=True) != match.config:
                    await self.triggers.update(tenant, match.id, spec.workflow, config, actor)
                made.append(TriggerMade(id=match.id, workflow=spec.workflow, kind=spec.kind))  # the address stays
                continue
            trigger, token = await self.triggers.create(tenant, spec.workflow, spec.kind, config, actor)
            path = f"/hooks/{trigger.id}/{token}" if token else None
            made.append(TriggerMade(id=trigger.id, workflow=spec.workflow, kind=spec.kind, webhook_path=path))
        for leftover in old:
            await self.triggers.delete(tenant, leftover.id, actor)
        return made

    async def new_webhook(self, tenant: str, name: str, actor: str) -> str:
        """A new webhook secret (the old one stops working): its path, shown once."""
        current = await self._current(tenant, name)
        if current is None:
            raise DeployError("This system isn't deployed yet")
        known = set(current.resources.get("triggers", []))
        hook = next(
            (t for t in await self.storage.triggers.list(tenant) if t.id in known and t.kind == "webhook"), None
        )
        if hook is None:
            raise DeployError("This system has no webhook")
        return f"/hooks/{hook.id}/{await self.triggers.new_webhook_token(tenant, hook.id, actor)}"

    async def remove(self, tenant: str, name: str, actor: str) -> bool:
        current = await self._current(tenant, name)
        await self._remove(tenant, current, actor)
        return current is not None

    async def _current(self, tenant: str, name: str) -> Deployment | None:
        return next((d for d in await self.storage.deployments.list(tenant) if d.template == name), None)

    async def _remove(self, tenant: str, deployment: Deployment | None, actor: str) -> None:
        """Deletes its workflows with their triggers, then the record."""
        if deployment is None:
            return
        for workflow in deployment.resources.get("workflows", []):
            await self.workflows.delete(tenant, workflow, actor)
        await self.storage.deployments.delete(tenant, deployment.id)

    def _settings(self, template: UseCaseTemplate, answers: dict[str, str], used: dict[str, str]) -> dict[str, str]:
        values: dict[str, str] = {}
        for key, spec in template.settings.items():
            value = (answers.get(key) or "").strip() or spec.default
            if not value and spec.default_from:
                value = values.get(spec.default_from, "") or (answers.get(spec.default_from) or "").strip()
            if spec.required and not value and (not spec.needs_slot or spec.needs_slot in used):  # its slot chosen
                raise DeployError(f"{spec.title} is needed")
            if spec.choices and value not in {c.value for c in spec.choices}:
                raise DeployError(f"{spec.title}: choose one from the list")
            if "{{" in value or "}}" in value or "[[" in value or len(value) > (1000 if spec.multiline else 300):
                raise DeployError(f"{spec.title} may not contain braces and must be short")
            values[key] = value
        if values.get("second_language") and values.get("second_language") == values.get("default_language"):
            raise DeployError("The second language must differ from the main language")
        return values

    async def _choices(self, tenant: str, spec: SlotSpec) -> list[ConnectionChoice]:
        """Soul's own store first when offered, then working connections that can fill the slot."""
        found = await self.storage.connections.list(tenant)
        listed = [
            ConnectionChoice(id=c.id, name=c.name, connector=c.connector)
            for c in found
            if c.connector in spec.connectors and c.owner_id is None and c.status == "active"
        ]
        own = [ConnectionChoice(id=BUILTIN, name=BUILTIN_NAME, connector=spec.builtin)] if spec.builtin else []
        return own + listed

    async def _check_target(
        self, tenant: str, template: UseCaseTemplate, settings: dict[str, str], connections: dict[str, str]
    ) -> None:
        """Ticket services other than Zendesk need the target project or repository."""
        for slot, spec in template.slots.items():
            connection = await self.storage.connections.get(tenant, connections[slot]) if slot in connections else None
            driver = DRIVERS.get(connection.connector) if connection is not None and spec.driver == "tickets" else None
            if driver is not None and driver.needs_target and not settings.get("ticket_target"):
                raise DeployError("Project or repository for the tickets is needed for this ticket service")

    async def _adapters(
        self, tenant: str, template: UseCaseTemplate, connections: dict[str, str]
    ) -> dict[str, tuple[str, str]]:
        """For slots with an adapter: the chosen connection's service (slot -> (adapter, service))."""
        found: dict[str, tuple[str, str]] = {}
        for slot, spec in template.slots.items():
            connection = await self.storage.connections.get(tenant, connections[slot]) if slot in connections else None
            if spec.adapter and connection is not None:
                found[slot] = (spec.adapter, connection.connector)
        return found

    @staticmethod
    def _unused(template: UseCaseTemplate, connections: dict[str, str]) -> set[str]:
        """Workflows of opt-in slots nobody picked."""
        return {w for slot, spec in template.slots.items() if slot not in connections for w in spec.unlocks}

    async def _connections(self, tenant: str, template: UseCaseTemplate, picked: dict[str, str]) -> dict[str, str]:
        chosen: dict[str, str] = {}
        for slot, spec in template.slots.items():
            options = await self._choices(tenant, spec)
            wanted = picked.get(slot)
            if spec.opt_in:  # only when picked: never read a mailbox just because it's connected
                if wanted and wanted != NOT_USED:
                    if wanted not in {o.id for o in options}:
                        raise DeployError(f"That connection can't fill: {spec.title}")
                    chosen[slot] = wanted
                continue
            if wanted == NOT_USED and not spec.required:  # an add-on turned off
                continue
            if wanted:
                if wanted not in {o.id for o in options}:
                    raise DeployError(f"That connection can't fill: {spec.title}")
                chosen[slot] = wanted
            elif len(options) == 1:
                chosen[slot] = options[0].id
            elif spec.builtin:  # several and none picked: Soul's own store
                chosen[slot] = BUILTIN
            elif spec.required:
                why = "connect a service for it first" if not options else "choose which connection to use"
                raise DeployError(f"{spec.title}: {why}")
        return chosen
