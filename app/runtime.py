"""SoulRuntime: builds every part of Soul once, for the API, workers and tests."""

import asyncio
import logging

import httpx

from app.agents.agent_action import AgentAction
from app.config import Settings
from app.connectors.address_guard import AddressGuard
from app.connectors.catalog import ConnectorCatalog
from app.domain.records import DEFAULT_TENANT_ID, Tenant
from app.engine.actions import ActionRegistry
from app.engine.data_actions import (
    DateAddAction,
    ListFindAction,
    ListFormatAction,
    ObjectFillAction,
    TextFindAction,
    TextParseAction,
)
from app.engine.flow_control import Rate, RateLimiter
from app.engine.kv_actions import KvDeleteAction, KvGetAction, KvListAction, KvSetAction
from app.engine.mail_actions import MailComposeAction, MailLanguageAction
from app.engine.mailbox_actions import MAILBOX_ACTIONS
from app.engine.market_actions import MARKET_ACTIONS, MarketAnalyze
from app.engine.market_refresh import MarketRefresh
from app.engine.market_world import MarketWorld
from app.engine.record_actions import RECORD_ACTIONS
from app.engine.run_conductor import RunConductor
from app.engine.scheduler import TriggerScheduler
from app.engine.ticket_actions import TICKET_ACTIONS
from app.engine.worker import Worker
from app.engine.workflow_actions import WorkflowRunAction, WorkflowStartAction
from app.gateway.gateway import AIGateway
from app.gateway.guard import GuardServerList, RouteGuard
from app.mcp_gateway.registry import McpRegistry
from app.services.alert_watch import AlertWatch
from app.services.approval_service import ApprovalService
from app.services.audit_service import AuditService
from app.services.auto_unseal_service import AutoUnsealService
from app.services.catalog_services import ConnectionService, WorkflowService
from app.services.connection_picks import ConnectionPicks
from app.services.connection_test import ConnectionTester
from app.services.kv_service import KvService
from app.services.node_heartbeat import NodeHeartbeat
from app.services.personal_automations import PersonalAutomations
from app.services.provider_key_service import ProviderKeyService
from app.services.publish_service import PublishService
from app.services.run_chains import RunChains
from app.services.run_service import RunService
from app.services.tenant_removal import TenantRemoval
from app.services.trigger_service import TriggerService
from app.services.vault_service import VaultService
from app.services.workflow_health import WorkflowHealth
from app.sitechat.actions import SiteChatLog
from app.sitechat.agent import SiteAgent
from app.sitechat.bot_check import BotCheck
from app.sitechat.knowledge import SiteKnowledge
from app.storage.factory import StorageFactory
from app.storage.ports import Storage
from app.usecases.catalog import UseCaseCatalog
from app.usecases.dashboard import DashboardService
from app.usecases.deploy_service import DeployService
from app.usecases.fit import FitCheck
from app.usecases.mail_templates import MailTemplates
from app.usecases.overview import SystemsOverview
from app.usecases.system_teams import SystemTeams
from app.vault.broker import CredentialBroker
from app.vault.credential_vault import CredentialVault
from app.vault.oauth import OAuthFlow
from app.vault.passphrase_key_store import PassphraseKeyStore
from app.whatsapp.agent import WhatsAppAgent
from app.whatsapp.memory import MemoryStore
from app.whatsapp.sender import WhatsAppSender
from app.whatsapp.webhook import AppSecrets

logger = logging.getLogger("soul")


class SoulRuntime:
    def __init__(
        self,
        settings: Settings,
        storage: Storage | None = None,
        http: httpx.AsyncClient | None = None,
        kdf: dict | None = None,
    ) -> None:
        self.settings = settings
        self.storage = storage or StorageFactory.create(settings.database_url)
        # one pool per node; redirects never followed (a login can't move hosts)
        self.http = http or httpx.AsyncClient(
            follow_redirects=False,
            limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
            timeout=httpx.Timeout(60, connect=10),
        )
        self.keys = PassphraseKeyStore(self.storage.vault, kdf=kdf)
        self.vault = CredentialVault(self.keys, self.storage.vault, self.storage.audit)
        self.actions = ActionRegistry()
        guard = AddressGuard(block_private=settings.private_urls == "block")
        # tenant-set AI provider and MCP addresses (marked requests); loopback only for self-hosted local models
        tenant_guard = AddressGuard(block_private=guard.block_private, allow_loopback=not guard.block_private)
        self.http.event_hooks["request"] = [*self.http.event_hooks["request"], tenant_guard.on_request]
        self.catalog = ConnectorCatalog(self.http, guard=guard).load()
        self.catalog.register(self.actions)
        self.usecases = UseCaseCatalog(self.catalog).load()
        self.fit_check = FitCheck(self.catalog)
        self.oauth = OAuthFlow(self.catalog, self.storage, self.vault, self.http)
        self.broker = CredentialBroker(self.vault, self.storage.connections, self.oauth)
        tenant_rate = Rate(settings.tenant_calls_per_minute, 60) if settings.tenant_calls_per_minute else None
        self.limiter = RateLimiter(self.storage.rate_limits, tenant_rate)
        self.conductor = RunConductor(self.storage, self.actions, self.broker, self.limiter)
        self.worker = Worker(
            self.storage.queue,
            self.conductor,
            concurrency=max(settings.worker_concurrency, 1),
            ready=lambda: not self.keys.sealed,
        )
        self.runs = RunService(self.storage)
        self.workflows = WorkflowService(self.storage, self.actions)
        self.conductor.on_finished = RunChains(self.storage, self.runs).after  # workflows waiting for another
        self.kv = KvService(self.storage, settings)
        self.health = WorkflowHealth(self.storage, lambda: self.keys.sealed)  # the workflow map's data
        for action in (KvGetAction, KvSetAction, KvDeleteAction, KvListAction):
            self.actions.add(action(self.kv))
        self.actions.add(MarketAnalyze())
        self.actions.add(MarketRefresh(self.actions, self.storage, self.kv))
        self.actions.add(MarketWorld(self.actions, self.kv))
        for market_action in MARKET_ACTIONS:  # the Stocks & Currencies Watch watchlist
            self.actions.add(market_action(self.kv))
        for record_action in RECORD_ACTIONS:  # own records: CRM contacts, deals, notes
            self.actions.add(record_action(self.kv))
        for ticket_action in TICKET_ACTIONS:  # helpdesk tickets (GitLab, Zendesk, GitHub, Jira)
            self.actions.add(ticket_action(self.actions, self.storage))
        for mailbox_action in MAILBOX_ACTIONS:  # a connected inbox as a source of emails
            self.actions.add(mailbox_action(self.actions, self.storage))
        self.actions.add(TextFindAction())
        self.actions.add(ListFindAction())
        self.actions.add(ListFormatAction())
        self.actions.add(DateAddAction())
        self.actions.add(ObjectFillAction())
        self.actions.add(TextParseAction())
        self.actions.add(WorkflowStartAction(self.runs, self.storage))
        self.actions.add(WorkflowRunAction(self.runs, self.storage))
        self.connections = ConnectionService(self.storage, self.catalog, self.vault)
        self.vault_admin = VaultService(self.keys, self.vault, self.storage.audit)
        self.triggers = TriggerService(self.storage, self.runs, self.actions)
        self.deployer = DeployService(self.storage, self.usecases, self.workflows, self.triggers)
        self.systems = SystemsOverview(self.storage, self.usecases)
        self.system_teams = SystemTeams(self.storage, self.usecases)
        self.mail = MailTemplates(self.kv, self.usecases)
        for action in (MailLanguageAction, MailComposeAction):
            self.actions.add(action(self.mail))
        self.dashboards = DashboardService(
            self.storage, self.usecases, self.actions, self.broker, self.limiter, self.runs
        )
        self.personal = PersonalAutomations(self.storage, self.catalog, self.workflows, self.triggers, self.runs)
        self.gateway = AIGateway(self.storage, self.broker, self.http, self.limiter)
        self.guard_servers = GuardServerList(self.kv, self.vault)
        self.gateway.guard = RouteGuard(self.guard_servers, self.http)  # Soul Guard: masking, attacks
        self.alerts = AlertWatch(self.storage)  # failed runs, budgets nearly used
        self.conductor.on_failed = self.alerts.run_failed
        self.gateway.on_usage = lambda route, key, workflow: self.alerts.spending(route.tenant_id, route, key, workflow)
        knowledge = SiteKnowledge(self.kv, self.actions)
        self.site_agent = SiteAgent(self.storage, self.gateway, knowledge, self.runs, BotCheck(self.http, self.broker))
        self.actions.add(SiteChatLog(self.storage))  # the website chat's dashboard
        self.whatsapp_agent = WhatsAppAgent(
            self.site_agent,
            MemoryStore(self.storage, self.vault),
            AppSecrets(self.kv, self.vault),
            WhatsAppSender(self.http, self.broker),
        )
        self.provider_keys = ProviderKeyService(self.storage, self.vault)
        self.connection_tests = ConnectionTester(
            self.storage, self.catalog, self.broker, self.gateway, self.limiter, self.provider_keys
        )
        self.connection_picks = ConnectionPicks(self.storage, self.catalog, self.broker, self.limiter)
        self.approvals = ApprovalService(self.storage)
        self.publishing = PublishService(self.storage, self.runs)
        self.mcp = McpRegistry(self.storage, self.vault, self.http)
        self.actions.add(AgentAction(self.gateway, self.actions, self.storage, self.mcp))
        self.scheduler = TriggerScheduler(
            self.storage, self.runs, self.actions, self.broker, self.limiter, ready=lambda: not self.keys.sealed
        )
        self.auto_unseal = AutoUnsealService(self.keys, self.storage.vault, self.storage.audit, settings, self.http)
        self.audit_log = AuditService(self.storage, settings.data_dir)
        self.tenant_removal = TenantRemoval(self.storage, self.audit_log, self.vault)
        self.heartbeat = NodeHeartbeat(self.storage.nodes, self.keys, settings)
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        if self.settings.is_sqlite:
            self.settings.data_dir.mkdir(parents=True, exist_ok=True)
            logger.warning("Using SQLite (%s): fine for a try, use MySQL for real work", self.settings.database_url)
        await self.storage.open()
        await self.storage.tenants.ensure(Tenant("Default", id=DEFAULT_TENANT_ID))
        await self.auto_unseal.on_start()
        await self.heartbeat.beat()
        if self.settings.worker_concurrency > 0:
            self._tasks = [
                asyncio.create_task(self.worker.run_forever()),
                asyncio.create_task(self.scheduler.run_forever()),
                asyncio.create_task(self.audit_log.run_daily()),
            ]
        self._tasks.append(asyncio.create_task(self.heartbeat.run_forever()))

    async def stop(self) -> None:
        self.worker.stop()
        self.scheduler.stop()
        self.audit_log.stop()
        self.heartbeat.stop()
        if self._tasks:
            await asyncio.gather(*self._tasks)
        self.keys.seal()
        await self.http.aclose()
        await self.storage.close()
