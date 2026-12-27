"""The FastAPI app. Run with run.py, or: .venv/bin/uvicorn app.main:app --port 8430"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import SOUL_VERSION, Settings
from app.log_redact import SecretUrlFilter
from app.routers import (
    alerts,
    approvals,
    audit,
    audit_account,
    budgets,
    catalog,
    connection_picks,
    gateway,
    gateway_api,
    gateway_mcp,
    gateway_providers,
    gateway_usage,
    guard_servers,
    helper,
    kv,
    mcp,
    mcp_servers,
    me,
    me_connections,
    me_personal,
    me_systems,
    me_usage,
    offers,
    publish,
    route_rename,
    runs,
    site_chat,
    systems_teams,
    tenant_budget,
    tenant_settings,
    tenants,
    triggers,
    usecases,
    vault,
    whatsapp_agent,
    workflow_health,
    workflow_totals,
    workflow_usage,
)
from app.runtime import SoulRuntime
from app.security import ApiToken


def create_app(settings: Settings | None = None, runtime: SoulRuntime | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        soul = runtime or SoulRuntime(settings)
        await soul.start()
        app.state.soul = soul
        app.state.api_token = ApiToken(settings)
        try:
            yield
        finally:
            await soul.stop()

    app = FastAPI(title="Soul", version=SOUL_VERSION, lifespan=lifespan)
    app.include_router(vault.router)
    app.include_router(vault.vault)
    app.include_router(vault.nodes)
    app.include_router(catalog.router)
    app.include_router(connection_picks.router)
    app.include_router(connection_picks.me_router)
    app.include_router(workflow_health.router)
    app.include_router(runs.router)
    app.include_router(triggers.router)
    app.include_router(triggers.hooks)
    app.include_router(gateway.v1)
    app.include_router(gateway_api.router)
    app.include_router(gateway_mcp.router)  # MCP for apps with a gateway key
    app.include_router(gateway.admin)
    app.include_router(gateway_usage.router)
    app.include_router(gateway_providers.router)
    app.include_router(route_rename.router)  # route renamed: references follow
    app.include_router(publish.router)
    app.include_router(me.router)
    app.include_router(me_connections.router)
    app.include_router(me_systems.router)  # systems shared with the caller's teams
    app.include_router(me_usage.router)  # My stats: what my runs used
    app.include_router(me_personal.router)  # users' one-action automations
    app.include_router(mcp.router)
    app.include_router(helper.router)
    app.include_router(budgets.router)
    app.include_router(approvals.router)
    app.include_router(mcp_servers.router)
    app.include_router(audit.router)
    app.include_router(audit_account.router)  # sign-ins and API keys from pAIring / Soul Cloud
    app.include_router(tenants.router)  # Soul Cloud: one tenant per organization
    app.include_router(workflow_usage.router)  # Soul Cloud: run usage for billing
    app.include_router(tenant_settings.router)  # tenant settings (default AI route)
    app.include_router(offers.router)  # Soul Cloud: models on platform keys
    app.include_router(kv.router)  # key-value store usage
    app.include_router(workflow_totals.router)  # runs and tokens per workflow
    app.include_router(systems_teams.router)  # system teams and usage
    app.include_router(usecases.systems)  # deployed systems and their health
    app.include_router(usecases.router)  # ready-made templates and the fit check
    app.include_router(tenant_budget.router)  # monthly AI budget, chats included
    app.include_router(alerts.router)  # failed runs, budgets nearly used
    app.include_router(site_chat.public)  # website chat agent widgets
    app.include_router(site_chat.admin)  # its knowledge, widget id and preview
    app.include_router(whatsapp_agent.public)  # WhatsApp agent: Meta's webhook
    app.include_router(whatsapp_agent.admin)  # its App Secret, webhook, knowledge, preview
    app.include_router(guard_servers.router)  # Soul Guard servers, set by the platform
    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
SecretUrlFilter.install()  # Telegram bot tokens are in addresses
app = create_app()
