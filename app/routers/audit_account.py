"""POST /api/audit/account: account events from pAIring / Soul Cloud (sign-in, sign-out, personal API keys), written
to the tenant's audit log. Only the token holder may call it, and only for these actions, so nothing else can be
faked."""

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.domain.records import AuditEvent
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.schemas.api import AuditEventOut
from app.security import current_tenant, require_token

router = APIRouter(prefix="/api/audit", dependencies=[Depends(require_token)], tags=["audit"])

AccountAction = Literal["account.login", "account.logout", "api_key.create", "api_key.delete"]


class AccountEventIn(BaseModel):
    action: AccountAction
    actor: str = Field(min_length=1, max_length=200)  # the person, as the app names them
    target: str = Field("", max_length=200)  # e.g. the API key's id
    detail: dict[str, Any] = Field(default_factory=dict, max_length=10)  # e.g. IP address, key name


@router.post("/account", response_model=AuditEventOut, status_code=201)
async def account_event(
    body: AccountEventIn, soul: SoulRuntime = Depends(runtime), tenant: str = Depends(current_tenant)
) -> AuditEventOut:
    detail = {k: v for k, v in body.detail.items() if isinstance(v, str | int | bool) and len(str(v)) <= 200}
    event = AuditEvent(tenant, body.actor, body.action, target=body.target, detail=detail)
    return AuditEventOut.model_validate(vars(await soul.storage.audit.append(event)))
