"""A workflow's steps as a tree: what each waits for (`after`, else the step above), what waits for it, and which
split its branch comes from. List order is always a valid run order (workflow.py checks on save)."""

from pydantic import Field

from app.engine.workflow import BranchSettings, RetryPolicy, StepDefinition, WorkflowDefinition


class BranchRetry(RetryPolicy):
    """A branch step's retries: every retry_every_seconds, max_retries times."""

    max_attempts: int = Field(6, ge=1, le=101)  # max_retries (up to 100) plus the first try

    def delay(self, attempt: int) -> float:
        return self.backoff_seconds


class StepGraph:
    def __init__(self, definition: WorkflowDefinition) -> None:
        self.order = [step.id for step in definition.steps]
        self.steps: dict[str, StepDefinition] = {step.id: step for step in definition.steps}
        self.parents: dict[str, list[str]] = {}
        self.children: dict[str, list[str]] = {step_id: [] for step_id in self.order}
        above = None
        for step in definition.steps:
            self.parents[step.id] = list(step.after) if step.after is not None else ([above] if above else [])
            for parent in self.parents[step.id]:
                self.children[parent].append(step.id)
            above = step.id

    def descendants(self, step_id: str) -> list[str]:
        """Every later step in the tree, in list order."""
        found: set[str] = set()
        todo = list(self.children[step_id])
        while todo:
            child = todo.pop()
            if child not in found:
                found.add(child)
                todo.extend(self.children[child])
        return [step_id for step_id in self.order if step_id in found]

    def ancestors(self, step_id: str) -> set[str]:
        """Every step it surely follows: the only results it may read."""
        found: set[str] = set()
        todo = list(self.parents[step_id])
        while todo:
            parent = todo.pop()
            if parent not in found:
                found.add(parent)
                todo.extend(self.parents[parent])
        return found

    def split_of(self, step_id: str) -> str | None:
        """The step whose branches this step is in (up its single-parent line). None outside branches."""
        current = step_id
        while len(self.parents[current]) == 1:
            parent = self.parents[current][0]
            if len(self.children[parent]) > 1:
                return parent
            current = parent
        return None

    def branch_settings(self, step_id: str) -> BranchSettings | None:
        split = self.split_of(step_id)
        return None if split is None else self.steps[split].branches or BranchSettings()

    def retry_for(self, step_id: str) -> RetryPolicy:
        """Branch steps retry by their split's settings; others by their own `retry`."""
        settings = self.branch_settings(step_id)
        if settings is None:
            return self.steps[step_id].retry
        return BranchRetry(max_attempts=settings.max_retries + 1, backoff_seconds=settings.retry_every_seconds)

    def ends(self) -> list[str]:
        """Steps nothing waits for: the results when no output is set."""
        return [step_id for step_id in self.order if not self.children[step_id]]
