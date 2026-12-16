"""The workflow format: a list of steps, each running one action. Stored as JSON (YAML is parsed first).

steps:
  - id: fetch
    use: http.request
    with: {url: "https://api.example.com/items/{{ input.item_id }}"}
  - id: tell
    use: slack.post_message
    connection: "<connection id>"
    with: {channel: "#ops", text: "Item: {{ steps.fetch.output.body.name }}"}
  - id: each
    use: slack.post_message
    for_each: "{{ steps.fetch.output.body.items }}"   # once per item; output is the list of results
    when: {value: "{{ item.priority }}", op: equals, to: high}   # with for_each: per item
    with: {channel: "#ops", text: "{{ item.name }}"}

Branches: `after` names the steps a step waits for (default: the step above). Steps after one step are branches
and run together; a step after several is a merge. The splitting step holds `branches`, the merge holds `merge`.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.engine.conditions import When


class RetryPolicy(BaseModel):
    max_attempts: int = Field(3, ge=1, le=20)
    backoff_seconds: float = Field(5, ge=0)  # doubles after each failed attempt

    def delay(self, attempt: int) -> float:
        return self.backoff_seconds * 2 ** (attempt - 1)


class BranchSettings(BaseModel):
    """Settings for a step with more than one next step."""

    at_once: int = Field(4, ge=1, le=32)  # branch steps at once (rate limits)
    retry_every_seconds: float = Field(60, ge=0)  # retry delay for a failed branch step
    max_retries: int = Field(5, ge=0, le=100)  # then the run fails, after other branches finish


class StepDefinition(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    use: str
    connection: str | None = None
    with_: dict[str, Any] = Field(default_factory=dict, alias="with")
    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    timeout_seconds: float = Field(300, gt=0)
    when: When | None = None  # else skipped (status "skipped", output null)
    # A list template: the action runs once per {{ item }} ({{ index }}). Also {"$flatten": "..."}.
    for_each: str | dict[str, Any] | None = None
    max_items: int = Field(100, ge=1, le=1000)  # a longer list fails the step
    after: list[str] | None = None  # steps it waits for; None: the one above, []: none
    when_not: Literal["continue", "skip_branch"] = "continue"  # `when` failed: go on, or skip the branch
    merge: Literal["all", "first"] = "all"  # several `after`: wait for all, or the first
    branches: BranchSettings | None = None  # several next steps: their settings


class WorkflowDefinition(BaseModel):
    steps: list[StepDefinition] = Field(min_length=1)
    title: str | None = Field(None, max_length=200)  # a personal automation's name
    personal_owner: str | None = Field(None, max_length=64)  # its user: builders' lists hide it
    output: Any = None  # template over input and steps; default: last step's output

    @field_validator("steps")
    @classmethod
    def _unique_ids(cls, steps: list[StepDefinition]) -> list[StepDefinition]:
        ids = [step.id for step in steps]
        if len(ids) != len(set(ids)):
            raise ValueError("Step ids must be unique")
        return steps

    @model_validator(mode="after")
    def _after_names_earlier_steps(self) -> "WorkflowDefinition":
        """A step waits only for steps above it, so every name exists and nothing loops."""
        seen: set[str] = set()
        for step in self.steps:
            for parent in step.after or []:
                if parent == step.id:
                    raise ValueError(f"Step {step.id} can't run after itself")
                if parent not in seen:
                    known = any(s.id == parent for s in self.steps)
                    where = "comes after it in the list (move it up)" if known else "doesn't exist"
                    raise ValueError(f"Step {step.id} runs after {parent}, which {where}")
            if step.after is not None and len(set(step.after)) != len(step.after):
                raise ValueError(f"Step {step.id} names a step twice in after")
            seen.add(step.id)
        return self

    def keys_from(self, step_id: str) -> list[str]:
        """This step and all after it: what a replay runs again. A branch beside it keeps its results."""
        from app.engine.graph import StepGraph  # graph.py builds on this

        if step_id not in {step.id for step in self.steps}:
            raise ValueError(f"No step {step_id!r}")
        return [step_id, *StepGraph(self).descendants(step_id)]
