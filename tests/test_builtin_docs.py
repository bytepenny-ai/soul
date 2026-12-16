"""Every built-in step is described for the editor, each field labeled."""

from app.engine.builtin_docs import BuiltinDocs
from app.runtime import SoulRuntime  # noqa: F401  (the registry is built there)


def test_every_system_step_is_described() -> None:
    import yaml

    described = {a["key"] for g in BuiltinDocs.groups() for a in g["actions"]}
    used: set[str] = set()
    for name in ("helpdesk", "crm"):
        data = yaml.safe_load(open(f"app/usecases/catalog/{name}.yaml", encoding="utf-8"))
        for flow in data["workflows"].values():
            used |= {s["use"] for s in flow["steps"] if s["use"].split(".")[0] not in ("mail_out", "agent")}
    assert used <= described, used - described


def test_each_field_has_a_label_and_a_kind() -> None:
    for group in BuiltinDocs.groups():
        for action in group["actions"]:
            assert action["about"], action["key"]
            for name, spec in action["params"].items():
                assert spec.get("title") and spec.get("type"), (action["key"], name)


def test_a_step_says_which_values_it_passes_on() -> None:
    by_key = {a["key"]: a for g in BuiltinDocs.groups() for a in g["actions"]}
    assert set(by_key["kv.get"]["outputs"]) == {"found", "value"}
    assert "created" in by_key["record.create"]["outputs"]
    for action in by_key.values():
        assert all(isinstance(k, str) and isinstance(v, str) and v for k, v in action["outputs"].items()), action["key"]
