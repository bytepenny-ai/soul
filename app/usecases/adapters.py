"""Lets a template slot be filled by any of several services (usecases/adapters/*.yaml). Templates write neutral
steps (`use: mail_out.send`); a deploy rewrites them for the chosen service. Only services with an entry are
offered. agent.run tools and connections are rewritten too."""

import re
from pathlib import Path
from typing import Any

import yaml

BUILT_IN = Path(__file__).resolve().parent / "adapters"
BLANK = re.compile(r"\(\(\s*([a-z_]+)\s*\)\)")


class SlotAdapters:
    def __init__(self, folder: Path = BUILT_IN) -> None:
        self.slots: dict[str, dict[str, dict[str, dict]]] = {}  # slot -> operation -> connector -> {use, with}
        for path in sorted(folder.glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.slots[data["slot"]] = data["operations"]

    def connectors(self, adapter: str) -> list[str]:
        """Services that can do all of an adapter's operations."""
        operations = self.slots.get(adapter, {})
        sets = [set(by_connector) for by_connector in operations.values()]
        common = set.intersection(*sets) if sets else set()
        first = next(iter(operations.values()), {})
        return [c for c in first if c in common]

    def apply(self, definition: dict[str, Any], adapters: dict[str, tuple[str, str]]) -> dict[str, Any]:
        """adapters: slot -> (adapter, chosen connector). Other steps are left as they are."""
        steps = [self._step(step, adapters) for step in definition.get("steps", [])]
        return {**definition, "steps": steps} if "steps" in definition else definition

    def _step(self, step: dict[str, Any], adapters: dict[str, tuple[str, str]]) -> dict[str, Any]:
        if step.get("use") == "agent.run":
            return self._agent(step, adapters)
        slot, _, operation = str(step.get("use", "")).partition(".")
        if slot not in adapters:
            return step
        adapter, connector = adapters[slot]
        target = self.slots.get(adapter, {}).get(operation, {}).get(connector)
        if target is None:
            raise ValueError(f"{connector} can't do {slot}.{operation}")
        return {**step, "use": target["use"], "with": self._clean(self._fill(target["with"], step.get("with", {})))}

    def _agent(self, step: dict[str, Any], adapters: dict[str, tuple[str, str]]) -> dict[str, Any]:
        params = step.get("with", {})
        tools, connections = [], dict(params.get("connections") or {})
        for key in params.get("tools") or []:
            slot, _, operation = str(key).partition(".")
            if slot in adapters:
                adapter, connector = adapters[slot]
                target = self.slots.get(adapter, {}).get(operation, {}).get(connector)
                if target is None:
                    raise ValueError(f"{connector} can't do {slot}.{operation}")
                key = target["use"]
                if slot in connections:
                    connections[connector] = connections.pop(slot)
            tools.append(key)
        if "tools" not in params:
            return step
        return {**step, "with": {**params, "tools": tools, "connections": connections}}

    def _fill(self, value: Any, neutral: dict[str, Any]) -> Any:
        if isinstance(value, str):
            whole = BLANK.fullmatch(value.strip())
            if whole:
                return neutral.get(whole.group(1), "")
            return BLANK.sub(lambda m: str(neutral.get(m.group(1), "")), value).strip()
        if isinstance(value, dict):
            return {k: self._fill(v, neutral) for k, v in value.items()}
        return value

    def _clean(self, value: Any) -> Any:
        """Drops what ended up empty (a blank reply-to or name)."""
        if isinstance(value, dict):
            cleaned = {k: self._clean(v) for k, v in value.items()}
            return {k: v for k, v in cleaned.items() if v not in ("", {}, "<>")}
        return value
