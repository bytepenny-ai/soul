"""Each Soul process reports every few seconds (soul_nodes): its address and vault state. pAIring lists nodes and
unseals sealed ones at once."""

import asyncio
import logging

from app.config import SOUL_VERSION, Settings
from app.domain.ids import utcnow
from app.domain.records import SoulNode
from app.storage.ports import NodeStore
from app.vault.passphrase_key_store import PassphraseKeyStore

logger = logging.getLogger("soul")
BEAT_SECONDS = 5


class NodeHeartbeat:
    def __init__(self, nodes: NodeStore, keys: PassphraseKeyStore, settings: Settings) -> None:
        self.nodes = nodes
        self.keys = keys
        self.settings = settings
        self.started_at = utcnow()
        self._stopping = asyncio.Event()

    async def beat(self) -> None:
        state = await self.keys.state()
        await self.nodes.beat(
            SoulNode(self.settings.node_name, self.settings.public_url, state.value, SOUL_VERSION, self.started_at)
        )

    async def run_forever(self) -> None:
        while not self._stopping.is_set():
            try:
                await self.beat()
            except Exception:  # database hiccup: retry next beat
                logger.exception("Node heartbeat failed")
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=BEAT_SECONDS)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stopping.set()
