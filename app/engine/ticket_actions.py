"""ticket.*: a helpdesk's tickets in whichever service its connection is (GitLab, Zendesk, GitHub, Jira), in one set
of shapes. `target` is the project or repository. Each job runs the service's own action."""

from typing import Any

from app.engine.actions import Action, ActionContext, ActionError, ActionRegistry
from app.storage.ports import Storage
from app.tickets import DRIVERS
from app.tickets.base import TicketDriver
from app.tickets.labels import LabelNames


class _TicketAction(Action):
    def __init__(self, actions: ActionRegistry, storage: Storage) -> None:
        self.actions = actions
        self.storage = storage

    async def run(self, context: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
        connection = (
            await self.storage.connections.get(context.tenant_id, context.connection_id)
            if context.connection_id
            else None
        )
        if connection is None:
            raise ActionError(f"Step {context.step_key!r} needs a connection to a ticket service")
        driver_class = DRIVERS.get(connection.connector)
        if driver_class is None:
            raise ActionError(f"{connection.connector} can't keep tickets here (it works with {', '.join(DRIVERS)})")

        async def run(name: str, fields: dict[str, Any]) -> Any:
            result = await self.actions.get(f"{connection.connector}.{name}").run(context, fields)
            return result.get("value", result) if isinstance(result, dict) else result

        driver = driver_class(run)
        target = str(params.get("target") or "").strip()
        if driver.needs_target and not target:
            raise ActionError("Say where the tickets are kept (the project, repository or project key)")
        return {"value": await self._do(driver, target, params)}

    async def _do(self, driver: TicketDriver, target: str, params: dict[str, Any]) -> Any:
        raise NotImplementedError

    @staticmethod
    def _id(params: dict[str, Any]) -> Any:
        if params.get("id") in (None, ""):
            raise ActionError("Say which ticket (id)")
        return params["id"]


class TicketCreate(_TicketAction):
    key, title = "ticket.create", "Create a ticket"

    async def _do(self, driver, target, params):
        if not str(params.get("title") or "").strip():
            raise ActionError("A ticket needs a title")
        return await driver.create(
            target, str(params["title"]), str(params.get("text") or ""), LabelNames.split(params.get("labels")),
            bool(params.get("confidential", True)), str(params.get("requester") or ""),
        )  # fmt: skip


class TicketGet(_TicketAction):
    key, title = "ticket.get", "Read a ticket"

    async def _do(self, driver, target, params):
        if not params.get("missing_ok"):
            return await driver.get(target, self._id(params))
        try:  # a number from an email subject may not exist: empty ticket, the workflow goes on
            return await driver.get(target, self._id(params))
        except Exception:  # noqa: BLE001 - any service refusal means "not found" here
            return driver.ticket("", "", "", "", [])


class TicketList(_TicketAction):
    key, title = "ticket.list", "Find tickets"

    async def _do(self, driver, target, params):
        state = str(params.get("state") or "opened")
        if state not in ("opened", "closed", "all"):
            raise ActionError("state is opened, closed or all")
        return await driver.find(target, state, LabelNames.split(params.get("labels")), int(params.get("limit") or 20))


class TicketComments(_TicketAction):
    key, title = "ticket.comments", "List a ticket's comments (newest first)"

    async def _do(self, driver, target, params):
        return await driver.comments(target, self._id(params), int(params.get("limit") or 20))


class TicketComment(_TicketAction):
    key, title = "ticket.comment", "Comment on a ticket"

    async def _do(self, driver, target, params):
        if not str(params.get("text") or "").strip():
            raise ActionError("A comment needs text")
        return await driver.comment(target, self._id(params), str(params["text"]), bool(params.get("internal", False)))


class TicketChange(_TicketAction):
    key, title = "ticket.change", "Change a ticket's labels or open/closed state"

    async def _do(self, driver, target, params):
        changes = params.get("changes") or {}
        if not isinstance(changes, dict):
            raise ActionError("changes is an object like {add_labels, remove_labels, state_event}")
        event = str(changes.get("state_event") or "")
        if event not in ("", "close", "reopen"):
            raise ActionError("state_event is close or reopen")
        add, remove = LabelNames.split(changes.get("add_labels")), LabelNames.split(changes.get("remove_labels"))
        remove = [x for x in remove if x not in add]  # label both added and removed: added
        if not (add or remove or event):
            raise ActionError("Nothing to change: give add_labels, remove_labels or state_event")
        return await driver.change(target, self._id(params), add, remove, event)


class TicketEditComment(_TicketAction):
    key, title = "ticket.edit_comment", "Change the text of a ticket's comment"

    async def _do(self, driver, target, params):
        text = str(params.get("text") or "").strip()
        if not text or params.get("comment_id") in (None, ""):
            raise ActionError("Give the comment_id and its new text")
        return await driver.edit_comment(target, self._id(params), params["comment_id"], text)


class TicketDeleteComment(_TicketAction):
    key, title = "ticket.delete_comment", "Delete a ticket's comment"

    async def _do(self, driver, target, params):
        if params.get("comment_id") in (None, ""):
            raise ActionError("Give the comment_id")
        return await driver.delete_comment(target, self._id(params), params["comment_id"])


TICKET_ACTIONS = (
    TicketCreate,
    TicketGet,
    TicketList,
    TicketComments,
    TicketComment,
    TicketChange,
    TicketEditComment,
    TicketDeleteComment,
)
