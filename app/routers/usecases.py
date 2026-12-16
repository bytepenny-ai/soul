"""/api/usecases: the ready-made templates, whether this organization can use them, and deploying them."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response

from app.engine.actions import ActionError
from app.plain_errors import plain
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.dashboard import ActionIn, ActionStartedOut, DashboardOut, LineEditIn, RowDetailOut
from app.schemas.mail import EmailIn, EmailsOut, MailPreviewIn, MailPreviewOut
from app.schemas.usecases import (
    DeployedOut,
    DeployFormOut,
    DeployIn,
    MemberOf,
    MembershipOut,
    SystemOut,
    UseCaseFit,
    WebhookOut,
)
from app.security import current_actor, current_tenant, require_admin_caller, require_builder_caller, require_token
from app.usecases.deploy_service import DeployError
from app.usecases.mail_templates import MailError

systems = APIRouter(
    prefix="/api/systems", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["usecases"]
)
router = APIRouter(
    prefix="/api/usecases", dependencies=[Depends(require_token), Depends(require_builder_caller)], tags=["usecases"]
)


async def _connected(soul: SoulRuntime, tenant: str) -> set[str]:
    """Connectors with a working company connection (personal logins don't count)."""
    return {c.connector for c in await soul.connections.list(tenant) if c.owner_id is None and c.status == "active"}


def _fit(soul: SoulRuntime, template, connected: set[str], deployed: set[str]) -> UseCaseFit:
    fit = soul.fit_check.check(template, connected)
    fit.deployed = template.template in deployed
    return fit


async def _deployed(soul: SoulRuntime, tenant: str) -> set[str]:
    return {d.template for d in await soul.storage.deployments.list(tenant)}


@router.get("", response_model=list[UseCaseFit])
async def usecases(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> list[UseCaseFit]:
    connected, deployed = await _connected(soul, tenant), await _deployed(soul, tenant)
    return [_fit(soul, t, connected, deployed) for t in soul.usecases.templates.values() if t.listed]


@router.get("/{template}", response_model=UseCaseFit)
async def usecase(
    template: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> UseCaseFit:
    found = soul.usecases.templates.get(template)
    if found is None or not found.listed:
        raise HTTPException(status_code=404, detail="No such template")
    return _fit(soul, found, await _connected(soul, tenant), await _deployed(soul, tenant))


@router.get("/{template}/deploy", response_model=DeployFormOut)
async def deploy_form(
    template: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> DeployFormOut:
    """The deploy form: questions, last answers, and connections for each slot."""
    try:
        return await soul.deployer.form(tenant, template)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such template") from error
    except DeployError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/{template}/deploy", response_model=DeployedOut, dependencies=[Depends(require_admin_caller)])
async def deploy(
    template: str,
    body: DeployIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> DeployedOut:
    """Creates the template's workflows and triggers, live. Redeploying replaces the first."""
    try:
        return await soul.deployer.deploy(tenant, template, body.settings, body.connections, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such template") from error
    except ValueError as error:  # DeployError and ValidationError are ValueErrors
        raise HTTPException(status_code=400, detail=plain(error)) from error


@router.delete("/{template}/deploy", status_code=204, dependencies=[Depends(require_admin_caller)])
async def remove(
    template: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> Response:
    """Removes the deployed template's workflows and triggers."""
    if not await soul.deployer.remove(tenant, template, actor):
        raise HTTPException(status_code=404, detail="It isn't deployed")
    return Response(status_code=204)


@systems.get("", response_model=list[SystemOut])
async def deployed_systems(
    soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> list[SystemOut]:
    """Every deployed system with its health (overview page)."""
    return await soul.systems.all(tenant)


@systems.get("/membership", response_model=MembershipOut)
async def membership(soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)) -> MembershipOut:
    """Which system owns each workflow and trigger (reads only the deployment records)."""
    found = MembershipOut(workflows={}, triggers={})
    for record in await soul.storage.deployments.list(tenant):
        template = soul.usecases.templates.get(record.template)
        who = MemberOf(template=record.template, title=template.title if template else record.template)
        found.workflows.update({name: who for name in record.resources.get("workflows", [])})
        found.triggers.update({trigger_id: who for trigger_id in record.resources.get("triggers", [])})
    return found


def _gone(error: Exception) -> HTTPException:
    """A dashboard call that can't be answered: not deployed, or a service refused."""
    return HTTPException(status_code=400, detail=plain(error))


@systems.get("/{template}/dashboard", response_model=DashboardOut)
async def dashboard(
    template: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> DashboardOut:
    """The system's rows, tiles and buttons, read live from its services."""
    try:
        return await soul.dashboards.board(tenant, template)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="No such dashboard") from error
    except (DeployError, ActionError) as error:
        raise _gone(error) from error


@systems.get("/{template}/dashboard/rows/{row_id}", response_model=RowDetailOut)
async def dashboard_row(
    template: str, row_id: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> RowDetailOut:
    """One row with its history (a ticket's comments)."""
    try:
        return await soul.dashboards.detail(tenant, template, row_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Not found") from error
    except (DeployError, ActionError) as error:
        raise _gone(error) from error


@systems.post(
    "/{template}/dashboard/rows/{row_id}/notes/{line_id}/{what}", response_model=ActionStartedOut, status_code=202
)
async def dashboard_note(
    template: str,
    row_id: str,
    line_id: str,
    what: Literal["edit", "delete"],
    body: LineEditIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ActionStartedOut:
    """Edits or deletes a history note; follow with GET runs/<run_id>."""
    try:
        text = body.text if what == "edit" else None
        run_id, workflow = await soul.dashboards.change_line(tenant, template, row_id, line_id, text, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Not found") from error
    except (DeployError, ActionError) as error:
        raise _gone(error) from error
    return ActionStartedOut(run_id=run_id, workflow=workflow)


@systems.post("/{template}/dashboard/actions/{action}", response_model=ActionStartedOut, status_code=202)
async def dashboard_action(
    template: str,
    action: str,
    body: ActionIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> ActionStartedOut:
    """Starts a dashboard button's workflow; follow with GET runs/<run_id>."""
    try:
        run_id, workflow = await soul.dashboards.act(tenant, template, action, body.row_id, body.form, actor)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="Not found") from error
    except (DeployError, ActionError) as error:
        raise _gone(error) from error
    return ActionStartedOut(run_id=run_id, workflow=workflow)


@systems.get("/{template}/emails", response_model=EmailsOut)
async def emails(
    template: str, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> EmailsOut:
    """The system's emails in every language: shipped wording and this organization's changes."""
    deployed = next((d for d in await soul.storage.deployments.list(tenant) if d.template == template), None)
    settings = deployed.settings if deployed else {}
    main, second = (
        soul.mail.language(settings.get("default_language")),
        soul.mail.language(settings.get("second_language"), ""),
    )
    try:
        return await soul.mail.overview(tenant, template, main, second)
    except LookupError as error:
        raise HTTPException(status_code=404, detail="This system has no emails to edit") from error


@systems.post("/{template}/webhook/new", response_model=WebhookOut, dependencies=[Depends(require_admin_caller)])
async def new_webhook(
    template: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
    actor: str = Depends(current_actor),
) -> WebhookOut:
    """A new webhook address (the old one stops working), shown only here."""
    try:
        return WebhookOut(webhook_path=await soul.deployer.new_webhook(tenant, template, actor))
    except (DeployError, ValueError) as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error


@systems.post("/{template}/emails/preview", response_model=MailPreviewOut)
async def preview_email(
    template: str, body: MailPreviewIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> MailPreviewOut:
    """An email's HTML: the Markdown being written, or an HTML wording with sample values."""
    found = soul.usecases.templates.get(template)
    if found is None or (body.email and body.email not in found.emails):
        raise HTTPException(status_code=404, detail="No such email")
    words = found.emails[body.email].placeholders if body.email else []
    return MailPreviewOut(html=soul.mail.preview(body.text, body.html, body.direction, body.lang, words))


@systems.put("/{template}/emails/{email}/{lang}", status_code=204, dependencies=[Depends(require_admin_caller)])
async def save_email(
    template: str,
    email: str,
    lang: str,
    body: EmailIn,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> Response:
    """Saves this organization's wording of an email in one language (saving adds a new language)."""
    try:
        await soul.mail.save(tenant, template, email, lang, body.subject, body.text, body.html)
    except ValueError as error:  # MailError, and the store's KvError
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return Response(status_code=204)


@systems.delete("/{template}/emails/{email}/{lang}", status_code=204, dependencies=[Depends(require_admin_caller)])
async def reset_email(
    template: str,
    email: str,
    lang: str,
    soul: SoulRuntime = Depends(runtime),
    tenant: str = Depends(current_tenant),
) -> Response:
    """Back to the shipped wording (a language Soul doesn't ship is removed)."""
    try:
        await soul.mail.reset(tenant, template, email, lang)
    except MailError as error:
        raise HTTPException(status_code=400, detail=plain(error)) from error
    return Response(status_code=204)
