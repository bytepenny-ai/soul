"""A system's email wording in any language: shipped (mail_data/<language>.yaml) and the tenant's own (namespace
_mail). Lookup: requested language, tenant default, English; the tenant's wording first in each."""

import re
from pathlib import Path
from typing import Any

import yaml

from app.schemas.mail import EmailLanguageOut, EmailOut, EmailsOut
from app.services.kv_service import KvService
from app.usecases.catalog import UseCaseCatalog
from app.usecases.mail_html import MailHtml
from app.usecases.mail_markdown import MailMarkdown

DATA = Path(__file__).resolve().parent / "mail_data"
NAMESPACE = "_mail"
LANG = re.compile(r"[a-z]{2,3}(-[a-z0-9]{2,8})?")
WORDS = re.compile(r"\{([a-z_]+)\}")
MAX_VALUE = 2000  # per value, so a huge field can't fill it
SAMPLE = {
    "name": "Dana",
    "ticket": "T-12",
    "subject": "Your request",
    "from_name": "Support",
    "reply": "Thank you for writing to us.\n\nWe fixed it: **please try again**.",
}


class MailError(ValueError):
    """Wording that can't be found or saved."""


class MailTemplates:
    def __init__(self, kv: KvService, catalog: UseCaseCatalog, folder: Path = DATA) -> None:
        self.kv = kv
        self.catalog = catalog
        self.shipped: dict[str, dict[str, dict[str, dict[str, str]]]] = {}  # language -> system -> email -> wording
        for path in sorted(folder.glob("*.yaml")):
            self.shipped[path.stem] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    @staticmethod
    def language(value: Any, fallback: str = "en") -> str:
        """A language code (he, HE, he_IL) in the kept form (he, he-il); else the fallback."""
        text = str(value or "").strip().lower().replace("_", "-")
        return text if LANG.fullmatch(text) else fallback

    @staticmethod
    def fill(text: str, values: dict[str, Any]) -> str:
        """{word} replaced in one pass (values with {braces} aren't filled again)."""
        return WORDS.sub(lambda m: str(values[m.group(1)])[:MAX_VALUE] if m.group(1) in values else m.group(0), text)

    def _shipped(self, lang: str, system: str, email: str) -> dict[str, str] | None:
        for code in (lang, lang.split("-")[0]):
            found = self.shipped.get(code, {}).get(system, {}).get(email)
            if found:
                return found
        return None

    async def resolve(
        self, tenant: str, system: str, email: str, langs: list[str], active: set[str] | None = None
    ) -> tuple[dict[str, str], str]:
        """The wording to use. The organization's own counts in any language; shipped wording only in active languages
        (main, second, English), so nothing unreviewed goes out."""
        tried: list[str] = []
        for lang in [*langs, "en"]:
            if not lang or lang in tried:
                continue
            tried.append(lang)
            custom = await self.kv.get(tenant, NAMESPACE, f"{system}/{email}/{lang}", system=True)
            if isinstance(custom, dict) and custom.get("subject") and custom.get("text"):
                return custom, lang
            shipped = self._shipped(lang, system, email) if active is None or lang in active else None
            if shipped:
                return shipped, lang
        raise MailError(f"No wording for the {email} email of {system}")

    async def compose(
        self, tenant: str, system: str, email: str, langs: list[str], values: dict[str, Any],
        active: set[str] | None = None, rich: str = "", direction: str = "",
    ) -> dict[str, str]:  # fmt: skip
        """Subject, plain text and HTML of one email. `rich` names a Markdown value (a reply): plain text drops
        its marks, HTML shows them. HTML is the organization's HTML wording if any, else made from the text."""
        wording, lang = await self.resolve(tenant, system, email, langs, active)
        subject = self.fill(wording["subject"], values)
        plain = {**values, **({rich: MailMarkdown.plain(str(values[rich]))} if rich in values else {})}
        written = str(values.get(rich, "")) if rich else ""
        way = MailHtml.direction(lang, written, explicit=direction)
        return {
            "subject": " ".join(subject.split())[:200],  # one line: no added headers
            "text": self.fill(wording["text"], plain),
            "html": MailHtml.wrap(self.body_html(wording, values, rich), way),
            "lang": lang,
        }

    def body_html(self, wording: dict[str, str], values: dict[str, Any], rich: str) -> str:
        if wording.get("html"):
            return MailHtml.fill(wording["html"], values, rich)
        marked = {k: (v if k == rich else MailMarkdown.literal(v)) for k, v in values.items()}
        return MailMarkdown.render(self.fill(wording["text"], marked))

    def preview(self, text: str, html: str, direction: str, lang: str, placeholders: list[str]) -> str:
        """An email preview: the Markdown being written, or an HTML wording with sample values."""
        way = MailHtml.direction(lang, text, explicit=direction)
        if not html.strip():
            return MailHtml.wrap(MailMarkdown.render(text), way)
        samples = {w: SAMPLE.get(w, w.replace("_", " ").title()) for w in placeholders}
        rich = next((w for w in ("reply", "text") if w in placeholders), "")
        if rich and text.strip():
            samples[rich] = text
        return MailHtml.wrap(MailHtml.fill(html, samples, rich), way)

    def _known(self, system: str, email: str) -> None:
        template = self.catalog.templates.get(system)
        if template is None or email not in template.emails:
            raise MailError(f"{system} has no email called {email}")

    async def overview(self, tenant: str, system: str, main: str, second: str = "") -> EmailsOut:
        """The emails in active languages (main, second, English) plus any the tenant added."""
        template = self.catalog.templates.get(system)
        if template is None or not template.emails:
            raise LookupError(system)
        emails = []
        for key, spec in template.emails.items():
            custom = {
                k.rsplit("/", 1)[1]: v
                for k, v in await self.kv.list(tenant, NAMESPACE, f"{system}/{key}/", 200, system=True)
                if isinstance(v, dict)
            }
            active = [code for code in dict.fromkeys([main, second, "en"]) if code]
            languages = [*active, *sorted(set(custom) - set(active))]
            rows = []
            for lang in languages:
                wording = custom.get(lang) or self._shipped(lang, system, key) or {}
                rows.append(
                    EmailLanguageOut(
                        lang=lang,
                        subject=wording.get("subject", ""),
                        text=wording.get("text", ""),
                        html=wording.get("html", ""),
                        custom=lang in custom,
                        shipped=self._shipped(lang, system, key) is not None,
                    )
                )
            emails.append(
                EmailOut(
                    key=key,
                    title=spec.title,
                    description=spec.description,
                    placeholders=spec.placeholders,
                    languages=rows,
                )
            )
        return EmailsOut(
            template=system, title=template.title, default_language=main, second_language=second, emails=emails
        )

    async def save(
        self, tenant: str, system: str, email: str, lang: str, subject: str, text: str, html: str = ""
    ) -> None:
        self._known(system, email)
        if self.language(lang, "") != lang:
            raise MailError("A language is a short code such as en, he, es or pt-br")
        allowed = set(self.catalog.templates[system].emails[email].placeholders)
        unknown = sorted({w for w in WORDS.findall(subject + text + html) if w not in allowed})
        if unknown:
            raise MailError(f"Unknown words in braces: {', '.join('{' + w + '}' for w in unknown)}")
        await self.kv.put(
            tenant,
            NAMESPACE,
            f"{system}/{email}/{lang}",
            {"subject": subject.strip(), "text": text, "html": MailHtml.clean(html).strip()},
            system=True,
        )

    async def reset(self, tenant: str, system: str, email: str, lang: str) -> bool:
        self._known(system, email)
        return await self.kv.delete(tenant, NAMESPACE, f"{system}/{email}/{lang}", system=True)
