"""Plain descriptions of Soul's built-in steps (builtin_actions.yaml) for the editor."""

from functools import cache
from pathlib import Path
from typing import Any

import yaml


class BuiltinDocs:
    PATH = Path(__file__).with_name("builtin_actions.yaml")

    @classmethod
    @cache
    def load(cls) -> dict[str, Any]:
        return yaml.safe_load(cls.PATH.read_text(encoding="utf-8"))

    @classmethod
    def groups(cls) -> list[dict[str, Any]]:
        """Each group (title, account kind) with its actions."""
        data = cls.load()
        out: list[dict[str, Any]] = []
        for name, group in data["groups"].items():
            actions = [
                {
                    "key": key,
                    "title": spec["title"],
                    "about": spec.get("about", ""),
                    "gives": spec.get("gives", ""),
                    "outputs": spec.get("outputs", {}),
                    "returns": spec.get("returns", "other"),
                    "params": spec.get("params", {}),
                }
                for key, spec in data["actions"].items()
                if spec["group"] == name
            ]
            out.append({"group": name, **group, "account_help": group.get("account_help", ""), "actions": actions})
        return out
