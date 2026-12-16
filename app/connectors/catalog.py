"""Loads the YAML connectors and registers their actions. Files that don't load are skipped, logged and listed in
`problems`, so one broken connector can't stop Soul."""

import logging
from pathlib import Path

import httpx
import yaml

from app.connectors.address_guard import AddressGuard
from app.connectors.http_action import HttpAction
from app.connectors.manifest import ActionSpec, ConnectorManifest
from app.connectors.native.factory import native_action
from app.engine.actions import Action, ActionRegistry

BUILT_IN = Path(__file__).resolve().parent / "catalog"
logger = logging.getLogger(__name__)


class ConnectorCatalog:
    def __init__(
        self, client: httpx.AsyncClient, folders: list[Path] | None = None, guard: AddressGuard | None = None
    ) -> None:
        self.client = client
        self.folders = folders or [BUILT_IN]
        self.guard = guard or AddressGuard()
        self.manifests: dict[str, ConnectorManifest] = {}
        self.problems: list[str] = []

    def load(self) -> "ConnectorCatalog":
        for folder in self.folders:
            for path in sorted(folder.glob("*.yaml")):
                try:
                    manifest = ConnectorManifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
                    if manifest.connector in self.manifests:
                        raise ValueError(f"connector {manifest.connector!r} is defined twice")
                except (ValueError, yaml.YAMLError, OSError) as error:  # ValidationError is a ValueError
                    self.problems.append(f"{path.name}: {error}")
                    logger.error("Connector file %s skipped: %s", path, error)
                    continue
                self.manifests[manifest.connector] = manifest
        return self

    def register(self, registry: ActionRegistry) -> None:
        for manifest in self.manifests.values():
            for name, spec in manifest.actions.items():
                registry.add(self.action_for(manifest, name, spec))

    def action_for(self, manifest: ConnectorManifest, name: str, spec: ActionSpec) -> Action:
        if manifest.driver == "http":
            return HttpAction(manifest, name, spec, self.client, self.guard)
        return native_action(manifest, name, spec, self.guard)

    def get(self, connector: str) -> ConnectorManifest | None:
        return self.manifests.get(connector)
