"""More of /v1 for gateway-key apps (besides gateway.py's model calls): the key's usage and, for keys that "may run
workflows", workflows published to everyone. The key is the only login."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.domain.caller import Caller
from app.domain.gateway import GatewayKey
from app.engine.flow_control import Rate, RateLimited
from app.gateway.gateway import GatewayRefused
from app.routers.deps import runtime
from app.runtime import SoulRuntime
from app.services.publish_service import NotPublished

router = APIRouter(prefix="/v1", tags=["gateway"])
RUNS_PER_MINUTE = 60  # runs a key with no limit may start


class RunStartIn(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"message": message, "type": "soul_gateway"}})


class KeyApi:
    """What a gateway key may do beyond model calls."""

    def __init__(self, soul: SoulRuntime, key: GatewayKey) -> None:
        self.soul = soul
        self.key = key
        self.caller = Caller(user_id=key.owner_id, name=f"API key: {key.name}", role="user")

    @classmethod
    async def of(cls, soul: SoulRuntime, authorization: str) -> "KeyApi":
        return cls(soul, await soul.gateway.authenticate(authorization.removeprefix("Bearer ").strip()))

    def may_run(self) -> None:
        if not self.key.workflows:
            raise GatewayRefused(403, "This key can't run workflows: turn on 'May run workflows' for it")

    async def usage(self) -> dict:
        month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        spent = await self.soul.storage.gateway.spent(self.key.tenant_id, month, self.key.id)
        key = self.key
        return {
            "name": key.name,
            "routes": key.routes or ["*"],
            "spent_this_month_usd": round(spent, 6),
            "monthly_budget_usd": key.monthly_budget_usd,
            "requests_per_minute": key.requests_per_minute,
            "local_only": key.local_only,
            "may_run_workflows": key.workflows,
        }

    async def _open(self, name: str):
        """A workflow anyone may run: published to all, no per-person limit."""
        published = await self.soul.storage.published.get(self.key.tenant_id, name)
        if published is None or published.groups or published.run_mode != "any":
            raise GatewayRefused(404, f"No workflow {name!r} is open to API keys")
        return published

    async def opened(self) -> list:
        """The workflows open to API keys (see _open)."""
        self.may_run()
        listed = await self.soul.storage.published.list(self.key.tenant_id)
        return [p for p in listed if not p.groups and p.run_mode == "any"]

    async def workflows(self) -> list[dict]:
        return [
            {
                "name": p.workflow_name,
                "title": p.title,
                "description": p.description,
                "input_schema": p.json_schema(),
            }
            for p in await self.opened()
        ]

    async def start(self, name: str, run_input: dict) -> dict:
        self.may_run()
        await self._open(name)
        await self._paced()
        try:
            run = await self.soul.publishing.run(self.key.tenant_id, name, run_input, self.caller)
        except NotPublished as error:
            raise GatewayRefused(404, str(error)) from error
        except ValueError as error:
            raise GatewayRefused(400, str(error)) from error
        return {"id": run.id, "workflow": name, "status": run.status.value}

    async def _paced(self) -> None:
        """Runs count against the key's rate; keys with no limit still start at most RUNS_PER_MINUTE."""
        rate = Rate(self.key.requests_per_minute or RUNS_PER_MINUTE, 60)
        bucket = f"gateway-key:{self.key.id}" if self.key.requests_per_minute else f"gateway-key-runs:{self.key.id}"
        try:
            await self.soul.limiter.acquire(self.key.tenant_id, bucket, rate)
        except RateLimited as limited:
            raise GatewayRefused(429, str(limited)) from limited

    async def run(self, run_id: str) -> dict:
        self.may_run()
        tenant = self.key.tenant_id
        run = await self.soul.storage.runs.get(tenant, run_id)
        version = await self.soul.storage.workflows.get_version(tenant, run.workflow_version_id) if run else None
        if run is None or version is None or run.started_by != self.key.owner_id:
            raise GatewayRefused(404, "No such run")
        await self._open(version.workflow_name)  # only workflows open to keys
        return {
            "id": run.id,
            "workflow": version.workflow_name,
            "status": run.status.value,
            "output": run.output,
            "error": run.error,
            "created_at": run.created_at,
            "finished_at": run.finished_at,
        }


@router.get("/usage", response_class=JSONResponse)
async def usage(soul: SoulRuntime = Depends(runtime), authorization: str = Header("")):
    try:
        return await (await KeyApi.of(soul, authorization)).usage()
    except GatewayRefused as error:
        return _error(error.status, str(error))


@router.get("/workflows", response_class=JSONResponse)
async def list_workflows(soul: SoulRuntime = Depends(runtime), authorization: str = Header("")):
    try:
        return {"object": "list", "data": await (await KeyApi.of(soul, authorization)).workflows()}
    except GatewayRefused as error:
        return _error(error.status, str(error))


@router.post("/workflows/{name}/runs", response_class=JSONResponse, status_code=202)
async def start_run(name: str, body: RunStartIn, soul: SoulRuntime = Depends(runtime), authorization: str = Header("")):
    try:
        return await (await KeyApi.of(soul, authorization)).start(name, body.input)
    except GatewayRefused as error:
        return _error(error.status, str(error))


@router.get("/runs/{run_id}", response_class=JSONResponse)
async def get_run(run_id: str, soul: SoulRuntime = Depends(runtime), authorization: str = Header("")):
    try:
        return await (await KeyApi.of(soul, authorization)).run(run_id)
    except GatewayRefused as error:
        return _error(error.status, str(error))
