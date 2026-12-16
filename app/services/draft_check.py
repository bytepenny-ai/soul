"""Checks a draft workflow (and trigger) without saving it, before a person sees it. Each problem is one sentence
naming the step, so the helper or the person can fix it."""

import json
import re
from typing import Any

from pydantic import ValidationError

from app.domain.triggers import CONFIGS, PollConfig
from app.engine.actions import ActionRegistry
from app.engine.graph import StepGraph
from app.engine.workflow import StepDefinition, WorkflowDefinition
from app.gateway.route_picker import RoutePicker
from app.storage.ports import Storage

STEP_REF = re.compile(r"\{\{\s*steps\.([A-Za-z0-9_]+)")
ITEM_REF = re.compile(r"\{\{\s*(item|index)\b")
OUTPUT_REF = re.compile(r"\{\{\s*steps\.([A-Za-z0-9_]+)\.output((?:\.[A-Za-z0-9_\-]+)*)\s*\}\}")
AGENT_NEEDS = ("model", "task")
# A placeholder like "<owner>/pairing" needing a real value (HTML tags aren't placeholders).
# placeholders.
PLACEHOLDER = re.compile(r"<([a-z][a-z0-9 _\-]{1,40})>", re.IGNORECASE)
HTML_TAGS = set(
    "a b i u p s br hr em strong small div span ul ol li h1 h2 h3 h4 h5 h6 code pre img table tr td th "
    "blockquote sub sup mark".split()
)


class DraftChecker:
    def __init__(self, storage: Storage, actions: ActionRegistry) -> None:
        self.storage = storage
        self.actions = actions

    async def check(self, tenant_id: str, definition: Any, trigger: dict | None = None) -> list[str]:
        try:
            parsed = WorkflowDefinition.model_validate(definition)
        except ValidationError as error:
            return [self._plain(error)]
        accounts = {c.id: c for c in await self.storage.connections.list(tenant_id) if c.owner_id is None}
        problems: list[str] = []
        earlier: set[str] = set()
        self.lists: dict[str, str] = {}
        self.nested: set[str] = set()  # loops whose entries are lists
        for number, step in enumerate(parsed.steps, 1):
            where = f"Step {number} ({step.id})"
            problems += self._step(where, step, earlier, accounts)
            problems += self._list_reads(
                where, [step.with_, step.for_each, step.when.model_dump() if step.when else None]
            )
            problems += self._nested_loop(where, step)
            self.lists.update(self._list_of(step))
            earlier.add(step.id)
        problems += self._list_reads("The output", [parsed.output])
        problems += self._unused(parsed)
        problems += await self.models(tenant_id, parsed)
        later = sorted(set(STEP_REF.findall(json.dumps(parsed.output))) - earlier)
        if later:
            problems.append(f"The output uses steps that don't exist: {', '.join(later)}")
        if trigger:
            problems += self._trigger(trigger, accounts)
        return problems

    def _step(self, where: str, step: StepDefinition, earlier: set[str], accounts: dict) -> list[str]:
        problems: list[str] = []
        if step.use not in self.actions.keys():
            return [f"{where}: there is no action {step.use!r}"]
        action = self.actions.get(step.use)
        spec = getattr(action, "spec", None)
        if spec is not None:
            missing = [n for n, p in spec.params.items() if p.required and p.default is None and n not in step.with_]
            unknown = [n for n in step.with_ if n not in spec.params]
            if missing:
                problems.append(f"{where}: fill in {', '.join(missing)}")
            if unknown:
                problems.append(
                    f"{where}: {step.use} has no field {', '.join(unknown)} (it has: {', '.join(spec.params)})"
                )
        elif step.use == "agent.run":
            missing = [n for n in AGENT_NEEDS if not step.with_.get(n)]
            if missing:
                problems.append(f"{where}: fill in {', '.join(missing)}")
        problems += self._account(
            where, step.use, step.connection, getattr(action, "needs_connection", False), accounts
        )
        problems += self._placeholders(where, step)
        used = json.dumps([step.with_, step.for_each, step.when.model_dump() if step.when else None])
        ahead = sorted(set(STEP_REF.findall(used)) - earlier)
        if ahead:
            problems.append(f"{where}: uses steps that don't run before it: {', '.join(ahead)}")
        if ITEM_REF.search(used) and step.for_each is None:
            problems.append(f"{where}: uses {{{{ item }}}} but has no for_each (Repeat for each)")
        return problems

    @staticmethod
    def _placeholders(where: str, step: StepDefinition) -> list[str]:
        """Fields still holding a placeholder like <owner>: only the person knows the value."""
        problems = []
        for field, value in step.with_.items():
            if step.use == "agent.run" and field == "model":
                continue  # models() says: "there is no AI route named '<route>'"
            names = [n for n in PLACEHOLDER.findall(json.dumps(value)) if n.lower() not in HTML_TAGS]
            if names:
                shown = value if isinstance(value, str) else json.dumps(value)
                problems.append(
                    f"{where}: replace the placeholder <{names[0]}> in {field} ({shown[:80]!r}) with the real value"
                )
        return problems

    async def models(self, tenant_id: str, parsed: WorkflowDefinition) -> list[str]:
        """An agent step's model must be a gateway route (templates like {{ input.model }} are left)."""
        agents = [(n, s) for n, s in enumerate(parsed.steps, 1) if s.use == "agent.run"]
        routes = sorted(await RoutePicker.usable_names(self.storage, tenant_id)) if agents else []
        problems = []
        for number, step in agents:
            model = step.with_.get("model")
            if isinstance(model, str) and model and "{{" not in model and model not in routes:
                choices = ", ".join(routes) if routes else "none yet: add one in Soul > AI gateway"
                problems.append(f"Step {number} ({step.id}): there is no AI route named {model!r}. Routes: {choices}")
        return problems

    def _unused(self, parsed: WorkflowDefinition) -> list[str]:
        """A read-only step whose result nothing uses (e.g. an AI step not given the posts it mentions)."""
        problems = []
        for number, step in enumerate(parsed.steps[:-1], 1):  # the last step's result is the output
            later = parsed.steps[number:]
            used = json.dumps([[s.with_, s.for_each, s.when.model_dump() if s.when else None] for s in later])
            used += json.dumps(parsed.output)
            if step.id in STEP_REF.findall(used) or not self._reads(step):
                continue
            problems.append(
                f"Step {number} ({step.id}): its result is never used. Pass it on where it's needed, like"
                f" {{{{ steps.{step.id}.output.value }}}} in a later step's text, or remove the step"
            )
        return problems

    def _reads(self, step: StepDefinition) -> bool:
        spec = getattr(self.actions.get(step.use), "spec", None) if step.use in self.actions.keys() else None
        if spec is None:
            return False
        return spec.returns == "list" or str(spec.method).upper() == "GET"

    @staticmethod
    def references(parsed: WorkflowDefinition) -> list[str]:
        """Steps (and output) reading a step that doesn't run before them. Save refuses these."""
        problems, earlier, graph = [], set(), StepGraph(parsed)
        for number, step in enumerate(parsed.steps, 1):
            used = set(
                STEP_REF.findall(json.dumps([step.with_, step.for_each, step.when.model_dump() if step.when else None]))
            )
            beside = sorted((used & earlier) - graph.ancestors(step.id))
            ahead = sorted(used - earlier)
            if ahead:
                problems.append(f"Step {number} ({step.id}) uses steps that don't run before it: {', '.join(ahead)}")
            if beside:  # a parallel branch: its result may be missing
                problems.append(
                    f"Step {number} ({step.id}) uses steps from a branch beside it: {', '.join(beside)}. "
                    "Make it run after them (after), or read them in a merge step"
                )
            earlier.add(step.id)
        later = sorted(set(STEP_REF.findall(json.dumps(parsed.output))) - earlier)
        if later:
            problems.append(f"The output uses steps that don't exist: {', '.join(later)}")
        return problems

    def _list_of(self, step: StepDefinition) -> dict[str, str]:
        """A loop's result is a list of item results; so is a list action's."""
        spec = getattr(self.actions.get(step.use), "spec", None) if step.use in self.actions.keys() else None
        returns_list = spec is not None and spec.returns == "list"
        if step.for_each is not None:
            if returns_list:
                self.nested.add(step.id)
            return {step.id: ""}
        if returns_list:
            return {step.id: "value" if spec.output is not None else "body"}
        return {}

    def _nested_loop(self, where: str, step: StepDefinition) -> list[str]:
        """A loop over list results (messages per channel) gives lists, not items."""
        if not isinstance(step.for_each, str):
            return []
        found = OUTPUT_REF.fullmatch(step.for_each.strip())
        if not found or found.group(1) not in self.nested or found.group(2):
            return []
        ref = f"steps.{found.group(1)}.output"
        return [
            f"{where}: each entry of {ref} is a list of its own (one per item of that loop), so item would be a list."
            f' Go over all of them as one list: "for_each": {{"$flatten": "{{{{ {ref} }}}}"}}'
        ]

    def _list_reads(self, where: str, values: list) -> list[str]:
        """A field read straight off a list. Use for_each, or pick one item (.0)."""
        problems = []
        for step_id, path in OUTPUT_REF.findall(json.dumps(values)):
            if step_id not in self.lists:
                continue
            root, parts = self.lists[step_id], [p for p in path.split(".") if p]
            if root:
                if not parts or parts[0] != root:
                    continue
                parts = parts[1:]
            if parts and not parts[0].isdigit():
                listed = f"steps.{step_id}.output" + (f".{root}" if root else "")
                problems.append(
                    f"{where}: {listed} is a list (one entry per item), so it has no {parts[0]!r}. Repeat the step for"
                    f' each item (for_each: "{{{{ {listed} }}}}", then {{{{ item.{parts[0]} }}}}),'
                    f" or take one item with {listed}.0.{parts[0]}"
                )
        return problems

    @staticmethod
    def _account(where: str, use: str, connection: str | None, needed: bool, accounts: dict) -> list[str]:
        if not needed:
            return []
        if not connection:
            return [f"{where}: choose an account for {use.split('.')[0]} (connect one in Connectors first if none)"]
        account = accounts.get(connection)
        if account is None:
            return [f"{where}: no company account with id {connection!r}"]
        if account.connector != use.split(".")[0]:
            return [f"{where}: the account {account.name!r} is for {account.connector}, not {use.split('.')[0]}"]
        action = use.split(".", 1)[1]
        for area in ((account.meta or {}).get("access") or {}).get("results", []):
            if area.get("status") == "no" and action in area.get("actions", []):
                return [f"{where}: the account {account.name!r} has no permission for {area['title']} (its last Test)"]
        return []

    def _trigger(self, trigger: dict, accounts: dict) -> list[str]:
        kind = trigger.get("kind")
        if kind not in CONFIGS:
            return [f"The trigger's kind must be one of: {', '.join(CONFIGS)}"]
        try:
            config = CONFIGS[kind].model_validate(trigger.get("config") or {})
        except ValidationError as error:
            return [f"The trigger: {self._plain(error)}"]
        if isinstance(config, PollConfig):
            if config.use not in self.actions.keys():
                return [f"The trigger: there is no action {config.use!r} to poll"]
            action = self.actions.get(config.use)
            return self._account("The trigger", config.use, config.connection, action.needs_connection, accounts)
        return []

    @staticmethod
    def _plain(error: ValidationError) -> str:
        parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()[:5]]
        return "Not valid: " + "; ".join(parts)
