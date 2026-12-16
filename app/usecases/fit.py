"""The fit check: per slot, is a connector connected (ready), in the catalog but unconnected (fillable), or missing?"""

from collections.abc import Iterable

from app.connectors.catalog import ConnectorCatalog
from app.records import BUILTIN_TITLE
from app.schemas.usecases import ConnectorChoice, SlotFit, UseCaseFit
from app.usecases.manifest import UseCaseTemplate


class FitCheck:
    def __init__(self, connectors: ConnectorCatalog) -> None:
        self.connectors = connectors

    def check(self, template: UseCaseTemplate, connected: Iterable[str]) -> UseCaseFit:
        have = set(connected)
        slots = [self._slot(key, spec, have) for key, spec in template.slots.items()]
        needs = [s for s in slots if s.required and s.state != "ready"]
        status = "ready" if not needs else "missing" if any(s.state == "missing" for s in needs) else "needs_connection"
        return UseCaseFit(
            template=template.template,
            title=template.title,
            description=template.description,
            audience=template.audience,
            status=status,
            slots=slots,
            deployable=template.deployable,
        )

    def _slot(self, key: str, spec, have: set[str]) -> SlotFit:
        choices = [self._choice(c, c in have) for c in spec.connectors if self.connectors.get(c) is not None]
        if spec.builtin:  # Soul's store: always there
            choices.insert(
                0, ConnectorChoice(connector=spec.builtin, title=BUILTIN_TITLE, connected=True, no_account=True)
            )
        state = "missing" if not choices else "ready" if any(c.connected for c in choices) else "fillable"
        return SlotFit(key=key, title=spec.title, required=spec.required, state=state, choices=choices)

    def _choice(self, connector: str, connected: bool) -> ConnectorChoice:
        manifest = self.connectors.get(connector)
        free = manifest.auth.type == "none"
        return ConnectorChoice(connector=connector, title=manifest.title, connected=connected or free, no_account=free)
