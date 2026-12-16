"""The website chat agent's knowledge: sections the company writes or imports from its pages (namespace
_site_agent). All of it goes with each question, so sizes are capped."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.engine.actions import ActionContext, ActionError, ActionRegistry
from app.engine.flow_control import RateLimited
from app.services.kv_service import KvService

NAMESPACE = "_site_agent"
MAX_SECTION_BYTES = 60_000  # under the 64 KB per value
MAX_TOTAL_BYTES = 200_000  # all sections: one question's load
MAX_SECTIONS = 30
SLUG = re.compile(r"[^a-z0-9]+")


class KnowledgeError(ValueError):
    pass


@dataclass
class Section:
    id: str
    title: str
    text: str
    source: str = ""  # source page; "" for written text
    updated_at: str = ""

    @property
    def size(self) -> int:
        return len(self.text.encode())


class SiteKnowledge:
    def __init__(self, kv: KvService, actions: ActionRegistry) -> None:
        self.kv = kv
        self.actions = actions

    async def sections(self, tenant: str, system: str) -> list[Section]:
        found = await self.kv.list(tenant, NAMESPACE, f"{system}/k/", MAX_SECTIONS, system=True)
        sections = [Section(**value) for _, value in found if isinstance(value, dict)]
        return sorted(sections, key=lambda s: s.title.lower())

    async def save(self, tenant: str, system: str, title: str, text: str, source: str = "", id: str = "") -> Section:
        title, text = title.strip()[:200], text.strip()
        if not title or not text:
            raise KnowledgeError("A section needs a title and some text")
        if len(text.encode()) > MAX_SECTION_BYTES:
            raise KnowledgeError(f"A section holds up to {MAX_SECTION_BYTES // 1000} KB: split it in two")
        others = [s for s in await self.sections(tenant, system) if s.id != id]
        if len(others) >= MAX_SECTIONS:
            raise KnowledgeError(f"Up to {MAX_SECTIONS} sections")
        if sum(s.size for s in others) + len(text.encode()) > MAX_TOTAL_BYTES:
            raise KnowledgeError(f"All sections together hold up to {MAX_TOTAL_BYTES // 1000} KB")
        section = Section(id or self._id(title, others), title, text, source, datetime.now(UTC).isoformat())
        await self.kv.put(tenant, NAMESPACE, f"{system}/k/{section.id}", vars(section), system=True)
        return section

    async def delete(self, tenant: str, system: str, id: str) -> bool:
        return await self.kv.delete(tenant, NAMESPACE, f"{system}/k/{id}", system=True)

    async def import_page(self, tenant: str, system: str, url: str) -> Section:
        """Reads a public page as a section; reimporting replaces it."""
        context = ActionContext(tenant, "", "site-agent-import", None, None)  # web pages need no connection
        try:
            answer = await self.actions.get("web.read_page").run(context, {"url": url, "max_chars": 40_000})
        except (ActionError, RateLimited) as error:
            raise KnowledgeError(f"Couldn't read the page: {error}") from error
        page: dict[str, Any] = answer.get("value") if isinstance(answer.get("value"), dict) else {}
        if not page.get("text"):
            raise KnowledgeError("That page has no text to import")
        same = next((s for s in await self.sections(tenant, system) if s.source == url), None)
        title = (page.get("title") or url).strip()
        return await self.save(tenant, system, title, page.get("text") or "", url, same.id if same else "")

    async def prompt_text(self, tenant: str, system: str) -> str:
        """Every section, as the knowledge part of the instructions."""
        return "\n\n".join(f"## {s.title}\n{s.text}" for s in await self.sections(tenant, system))

    @staticmethod
    def _id(title: str, others: list[Section]) -> str:
        base = SLUG.sub("-", title.lower()).strip("-")[:40] or "section"
        taken = {s.id for s in others}
        return next(name for n in range(1, 1000) if (name := base if n == 1 else f"{base}-{n}") not in taken)
