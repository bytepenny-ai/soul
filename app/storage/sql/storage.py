"""SqlStorage: every store on one SQL database (MySQL 8; SQLite for tests)."""

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.storage import ports
from app.storage.sql.alert_store import SqlAlertStore
from app.storage.sql.audit_log import SqlAuditLog
from app.storage.sql.automation_store import SqlAgentSessionStore, SqlApprovalStore, SqlPublishStore
from app.storage.sql.database import SqlDatabase
from app.storage.sql.deployment_store import SqlDeploymentStore
from app.storage.sql.gateway_store import SqlGatewayStore
from app.storage.sql.job_queue import SqlJobQueue
from app.storage.sql.kv_store import SqlTenantKvStore
from app.storage.sql.mcp_store import SqlMcpStore
from app.storage.sql.node_store import SqlNodeStore
from app.storage.sql.offer_store import SqlOfferStore
from app.storage.sql.rate_limit_store import SqlRateLimitStore
from app.storage.sql.record_stores import SqlConnectionStore, SqlTenantStore, SqlVaultStore, SqlWorkflowStore
from app.storage.sql.run_stores import SqlRunStore, SqlStepJournal
from app.storage.sql.sitechat_store import SqlSiteChatStore
from app.storage.sql.trigger_store import SqlTriggerStore
from app.storage.sql.user_ai_params_store import SqlUserAiParamsStore
from app.storage.sql.whatsapp_store import SqlWhatsAppChatStore
from app.storage.sql.workflow_usage_store import SqlWorkflowUsageStore

MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations"


class SchemaMigrator:
    """Migrates to the newest Alembic revision when Soul starts."""

    def __init__(self, sync_url: str) -> None:
        self.config = Config()
        self.config.set_main_option("script_location", str(MIGRATIONS))
        self.config.set_main_option("sqlalchemy.url", sync_url.replace("%", "%%"))

    async def upgrade(self) -> None:
        await asyncio.to_thread(command.upgrade, self.config, "head")


class SqlStorage(ports.Storage):
    def __init__(self, url: str, migrate: bool = True) -> None:
        self.db = SqlDatabase(url)
        self.migrate = migrate
        self.tenants = SqlTenantStore(self.db)
        self.workflows = SqlWorkflowStore(self.db)
        self.runs = SqlRunStore(self.db)
        self.journal = SqlStepJournal(self.db)
        self.workflow_usage = SqlWorkflowUsageStore(self.db)
        self.kv = SqlTenantKvStore(self.db)
        self.deployments = SqlDeploymentStore(self.db)
        self.user_ai_params = SqlUserAiParamsStore(self.db)
        self.queue = SqlJobQueue(self.db)
        self.vault = SqlVaultStore(self.db)
        self.connections = SqlConnectionStore(self.db)
        self.audit = SqlAuditLog(self.db)
        self.rate_limits = SqlRateLimitStore(self.db)
        self.triggers = SqlTriggerStore(self.db)
        self.gateway = SqlGatewayStore(self.db)
        self.offers = SqlOfferStore(self.db)
        self.published = SqlPublishStore(self.db)
        self.approvals = SqlApprovalStore(self.db)
        self.agent_sessions = SqlAgentSessionStore(self.db)
        self.nodes = SqlNodeStore(self.db)
        self.mcp = SqlMcpStore(self.db)
        self.alerts = SqlAlertStore(self.db)
        self.site_chats = SqlSiteChatStore(self.db)
        self.wa_chats = SqlWhatsAppChatStore(self.db)

    async def open(self) -> None:
        if self.migrate:
            await SchemaMigrator(self.db.sync_url).upgrade()

    async def close(self) -> None:
        await self.db.close()
