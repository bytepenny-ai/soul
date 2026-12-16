"""API access. One token (pAIring's), from SOUL_API_TOKEN or data/api_token. pAIring names the caller with
X-Soul-User, X-Soul-Actor and X-Soul-Role; without them the caller is an admin. X-Soul-Tenant picks the Soul Cloud
organization."""

import hmac
import logging
import os
import re
import secrets
import time

from fastapi import Header, HTTPException, Request

from app.config import Settings
from app.domain.caller import ROLES, Caller
from app.domain.records import DEFAULT_TENANT_ID

logger = logging.getLogger("soul")


class ApiToken:
    def __init__(self, settings: Settings) -> None:
        self.value = settings.api_token or self._from_file(settings)

    @staticmethod
    def _from_file(settings: Settings) -> str:
        path = settings.data_dir / "api_token"
        if path.exists():
            return path.read_text().strip()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        token = secrets.token_urlsafe(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as file:
            file.write(token + "\n")
        logger.warning("Made a new API token in %s: give it to pAIring to connect", path)
        return token

    def matches(self, given: str) -> bool:
        return hmac.compare_digest(given.encode(), self.value.encode())


async def require_token(request: Request, authorization: str = Header("")) -> None:
    token: ApiToken = request.app.state.api_token
    scheme, _, given = authorization.partition(" ")
    if scheme.lower() != "bearer" or not given or not token.matches(given):
        raise HTTPException(
            status_code=401, detail="A valid API token is needed", headers={"WWW-Authenticate": "Bearer"}
        )


TENANT_ID = re.compile(r"[0-9a-f]{32}")
KNOWN_TENANT_SECONDS = 60  # deleted tenants are refused on all nodes within this
_known_tenants: dict[str, float] = {}  # tenant id -> last seen existing


async def current_tenant(request: Request) -> str:
    """The call's tenant: default, or X-Soul-Tenant (token holder only). Unknown ones are refused."""
    tenant = request.headers.get("x-soul-tenant", "").strip()
    if not tenant or tenant == DEFAULT_TENANT_ID:
        return DEFAULT_TENANT_ID
    if not TENANT_ID.fullmatch(tenant):
        raise HTTPException(status_code=400, detail="X-Soul-Tenant is not a tenant id")
    if time.monotonic() - _known_tenants.get(tenant, -KNOWN_TENANT_SECONDS) >= KNOWN_TENANT_SECONDS:
        if await request.app.state.soul.storage.tenants.get(tenant) is None:
            _known_tenants.pop(tenant, None)
            raise HTTPException(status_code=403, detail="Unknown tenant")
        _known_tenants[tenant] = time.monotonic()
    return tenant


def forget_tenant(tenant_id: str) -> None:
    """A tenant was deleted here: refuse it from now on (other nodes within KNOWN_TENANT_SECONDS)."""
    _known_tenants.pop(tenant_id, None)


async def require_platform(request: Request) -> None:
    """Install-wide parts (vault, nodes, tenants) are the platform's: tenant calls are refused."""
    if await current_tenant(request) != DEFAULT_TENANT_ID:
        raise HTTPException(status_code=403, detail="Only the platform manages this")


def caller_of(request: Request) -> Caller:
    """X-Soul-Groups: comma-separated group ids."""
    role = request.headers.get("x-soul-role", "admin")
    if role not in ROLES:
        raise HTTPException(status_code=400, detail=f"X-Soul-Role must be one of {', '.join(ROLES)}")
    groups = tuple(g for g in request.headers.get("x-soul-groups", "").split(",") if g.strip())
    return Caller(request.headers.get("x-soul-user") or None, request.headers.get("x-soul-actor", "api"), role, groups)


async def current_caller(request: Request) -> Caller:
    return caller_of(request)


async def require_admin_caller(request: Request) -> Caller:
    caller = caller_of(request)
    if not caller.is_admin:
        raise HTTPException(status_code=403, detail="Admins only")
    return caller


async def require_builder_caller(request: Request) -> Caller:
    """Admins and builders: connections, workflows, triggers and runs. The rest stays admin-only."""
    caller = caller_of(request)
    if not caller.builds:
        raise HTTPException(status_code=403, detail="Admins and builders only")
    return caller


async def require_user_caller(request: Request) -> Caller:
    caller = caller_of(request)
    if not caller.user_id:
        raise HTTPException(status_code=400, detail="X-Soul-User is needed: say which user this is for")
    return caller


async def current_actor(x_soul_actor: str = Header("api", max_length=200)) -> str:
    """The caller's name for the audit log (pAIring's signed-in user)."""
    return x_soul_actor
