"""After Test passes: which areas a login reaches, from the connector's `access` probes (harmless reads): "yes", "no"
or "unknown". Saved as meta.access for lists, the helper and the draft check."""

from datetime import UTC, datetime
from typing import Any

from app.connectors.http_action import HttpAction
from app.connectors.manifest import ConnectorManifest
from app.engine.actions import ActionContext, ActionError
from app.engine.flow_control import RateLimited
from app.templating import Template, TemplateError

REFUSED = ("HTTP 401", "HTTP 403")


class AccessChecker:
    def __init__(self, client) -> None:
        self.client = client

    async def run(self, manifest: ConnectorManifest, context: ActionContext) -> list[dict[str, Any]]:
        probes: dict[str, Any] = {}
        results = []
        for probe in manifest.access:
            status, note = await self._try(manifest, probe, context, probes)
            try:
                on = str(Template.render(probe.checked_on, {"probes": probes})) if probe.checked_on else ""
            except TemplateError:
                on = ""
            results.append({"title": probe.title, "actions": probe.actions, "status": status, "note": note, "on": on})
        return results

    async def _try(self, manifest, probe, context, probes: dict) -> tuple[str, str]:
        try:
            scope = {"probes": probes}
            # only probe answers are filled here; {{ secret.x }} belongs to the request
            call = probe.call.model_copy(
                update={
                    "url": Template.render(probe.call.url, scope) if "probes." in probe.call.url else probe.call.url,
                    "query": Template.render(probe.call.query, scope),
                }
            )
        except TemplateError:
            return "unknown", "nothing to check it with (an earlier check found nothing)"
        try:
            probes[probe.name] = await HttpAction(manifest, f"access_{probe.name}", call, self.client).run(context, {})
        except RateLimited:
            return "unknown", "the service asked to slow down"
        except ActionError as error:
            text = str(error)
            if any(code in text for code in REFUSED):
                return "no", "no permission"
            return "unknown", text[:160]
        return "yes", ""

    @staticmethod
    def saved(results: list[dict]) -> dict:
        return {"checked_at": datetime.now(UTC).isoformat(timespec="seconds"), "results": results}
