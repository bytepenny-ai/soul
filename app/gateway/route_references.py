"""Everything naming an AI route: steps, fallbacks, gateway keys, the tenant default and deployed systems. A rename
would leave these dangling: repoint() moves them all at once, and missing() lists names no route has."""

from dataclasses import dataclass, field

from app.domain.records import AuditEvent
from app.storage.ports import Storage
from app.usecases.catalog import UseCaseCatalog

AGENT = "agent.run"


@dataclass
class Repointed:
    workflows: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)  # whose fallbacks named it
    keys: list[str] = field(default_factory=list)
    systems: list[str] = field(default_factory=list)  # deployed systems naming it
    default_route: bool = False


@dataclass
class MissingRoute:
    name: str
    workflows: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    systems: list[str] = field(default_factory=list)
    default_route: bool = False


class RouteReferences:
    def __init__(self, storage: Storage, usecases: UseCaseCatalog | None = None) -> None:
        self.storage = storage
        self.usecases = usecases

    @staticmethod
    def _names(step: dict) -> list[str]:
        """Route names a step uses: an AI step's model and any `route` parameter."""
        given = step.get("with") or {}
        found = [given.get("model")] if step.get("use") == AGENT else []
        found.append(given.get("route"))
        return [n for n in found if isinstance(n, str) and n]

    @staticmethod
    def _moved(step: dict, old: str, new: str) -> dict:
        given = dict(step.get("with") or {})
        if step.get("use") == AGENT and given.get("model") == old:
            given["model"] = new
        if given.get("route") == old:
            given["route"] = new
        moved = {**step, "with": given}
        if isinstance(step.get("when"), dict) and step["when"].get("value") == old:
            moved["when"] = {**step["when"], "value": new}  # e.g. "run only when a route is set"
        return moved

    def _route_answers(self, template: str) -> list[str]:
        spec = self.usecases.templates.get(template) if self.usecases else None
        return [key for key, field_spec in (spec.settings.items() if spec else []) if field_spec.route]

    async def repoint(self, tenant_id: str, old: str, new: str, actor: str) -> Repointed:
        """Every reference to `old` now names `new` (the caller checks it exists)."""
        done = Repointed()
        for version in await self.storage.workflows.list_latest(tenant_id):
            steps = version.definition.get("steps") or []
            if not any(old in self._names(s) for s in steps):
                continue
            moved = [self._moved(s, old, new) for s in steps]
            saved = await self.storage.workflows.add_version(
                tenant_id, version.workflow_name, {**version.definition, "steps": moved}
            )
            detail = {"version": saved.version, "route": {"from": old, "to": new}}
            await self.storage.audit.append(
                AuditEvent(tenant_id, actor, "workflow.save", target=version.workflow_name, detail=detail)
            )
            done.workflows.append(version.workflow_name)
        for route in await self.storage.gateway.routes(tenant_id):
            if old in route.fallbacks:
                moved_names = dict.fromkeys(new if f == old else f for f in route.fallbacks)
                route.fallbacks = [f for f in moved_names if f != route.name]  # never its own fallback
                await self.storage.gateway.save_route(route)
                done.routes.append(route.name)
        for key in await self.storage.gateway.keys(tenant_id):
            if old in key.routes:
                key.routes = list(dict.fromkeys(new if r == old else r for r in key.routes))
                await self.storage.gateway.save_key(key)
                done.keys.append(key.name)
        for deployment in await self.storage.deployments.list(tenant_id):
            keys = [k for k in self._route_answers(deployment.template) if deployment.settings.get(k) == old]
            if keys:
                deployment.settings = {**deployment.settings, **dict.fromkeys(keys, new)}
                await self.storage.deployments.save(deployment)
                done.systems.append(deployment.template)
        tenant = await self.storage.tenants.get(tenant_id)
        if tenant is not None and tenant.default_route == old:
            await self.storage.tenants.set_default_route(tenant_id, new)
            done.default_route = True
        return done

    async def missing(self, tenant_id: str) -> list[MissingRoute]:
        """Route names in use that no route has (templates excluded)."""
        names = {n for r in await self.storage.gateway.routes(tenant_id) for n in (r.name, r.id)}
        found: dict[str, MissingRoute] = {}

        def note(name: object) -> MissingRoute | None:
            if not isinstance(name, str) or not name or "{{" in name or name in names:
                return None
            return found.setdefault(name, MissingRoute(name))

        for version in await self.storage.workflows.list_latest(tenant_id):
            used = [n for s in version.definition.get("steps") or [] for n in self._names(s)]
            for name in dict.fromkeys(used):
                if (gap := note(name)) is not None:
                    gap.workflows.append(version.workflow_name)
        for route in await self.storage.gateway.routes(tenant_id):
            for name in route.fallbacks:
                if (gap := note(name)) is not None:
                    gap.routes.append(route.name)
        for key in await self.storage.gateway.keys(tenant_id):
            for name in key.routes:
                if (gap := note(name)) is not None:
                    gap.keys.append(key.name)
        for deployment in await self.storage.deployments.list(tenant_id):
            for key in self._route_answers(deployment.template):
                if (gap := note(deployment.settings.get(key))) is not None:
                    gap.systems.append(deployment.template)
        tenant = await self.storage.tenants.get(tenant_id)
        if tenant is not None and (gap := note(tenant.default_route)) is not None:
            gap.default_route = True
        return sorted(found.values(), key=lambda m: m.name)
