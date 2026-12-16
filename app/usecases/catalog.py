"""Loads the YAML templates. Files that don't load are skipped and listed in `problems`, like the connector catalog."""

import logging
from pathlib import Path

import yaml

from app.connectors.catalog import ConnectorCatalog
from app.tickets import DRIVERS
from app.usecases.adapters import SlotAdapters
from app.usecases.manifest import UseCaseTemplate

BUILT_IN = Path(__file__).resolve().parent / "catalog"
logger = logging.getLogger(__name__)


class UseCaseCatalog:
    def __init__(self, connectors: ConnectorCatalog, folders: list[Path] | None = None) -> None:
        self.connectors = connectors
        self.folders = folders or [BUILT_IN]
        self.adapters = SlotAdapters()
        self.templates: dict[str, UseCaseTemplate] = {}
        self.problems: list[str] = []

    def load(self) -> "UseCaseCatalog":
        for folder in self.folders:
            for path in sorted(folder.glob("*.yaml")):
                try:
                    template = UseCaseTemplate.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
                    self._check(template, path)
                except (ValueError, yaml.YAMLError, OSError) as error:  # ValidationError is a ValueError
                    self.problems.append(f"{path.name}: {error}")
                    logger.error("Use-case file %s skipped: %s", path, error)
                    continue
                self.templates[template.template] = template
        self.templates = dict(sorted(self.templates.items(), key=lambda item: item[1].order))  # stable: names next
        return self

    def _check(self, template: UseCaseTemplate, path: Path) -> None:
        if template.template != path.stem:
            raise ValueError(f"template {template.template!r} must match the file name")
        if template.template in self.templates:
            raise ValueError(f"template {template.template!r} is defined twice")
        for slot, spec in template.slots.items():
            unknown = [c for c in spec.connectors if self.connectors.get(c) is None]
            if unknown:
                raise ValueError(f"slot {slot!r} names unknown connectors: {', '.join(unknown)}")
            if spec.driver == "tickets":
                lacking = [c for c in spec.connectors if c not in DRIVERS]
                if lacking:
                    raise ValueError(f"slot {slot!r}: no ticket driver for {', '.join(lacking)}")
            if spec.adapter:
                lacking = [c for c in spec.connectors if c not in self.adapters.connectors(spec.adapter)]
                if lacking:
                    raise ValueError(f"slot {slot!r}: no adapter {spec.adapter!r} entry for {', '.join(lacking)}")
