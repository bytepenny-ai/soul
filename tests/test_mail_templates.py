"""Email wording: shipped languages, the organization's own wording in its store, fallback order, and {words}."""

import dataclasses

import httpx
import pytest

from app.config import Settings
from app.connectors.catalog import ConnectorCatalog
from app.domain.records import Tenant
from app.engine.actions import ActionContext, ActionError
from app.engine.mail_actions import MailComposeAction, MailLanguageAction
from app.services.kv_service import KvService
from app.usecases.catalog import UseCaseCatalog
from app.usecases.mail_templates import MailError, MailTemplates

T = "a" * 32
HEBREW_HELLO = "\u05e9\u05dc\u05d5\u05dd"


@pytest.fixture
async def mail(storage, tmp_path):
    await storage.tenants.ensure(Tenant("T", id=T))
    kv = KvService(storage, dataclasses.replace(Settings(data_dir=tmp_path)))
    catalog = UseCaseCatalog(ConnectorCatalog(httpx.AsyncClient()).load()).load()
    return MailTemplates(kv, catalog)


VALUES = {"name": "Dana", "ticket": "T-7", "subject": "Printer", "from_name": "Acme"}


async def test_shipped_languages_and_the_fallback_order(mail):
    english = await mail.compose(T, "helpdesk", "confirmation", ["ja", "en"], VALUES)  # nothing shipped in Japanese
    assert english["lang"] == "en" and english["subject"] == "We received your request (T-7)"
    hebrew = await mail.compose(T, "helpdesk", "confirmation", ["he-il", "en"], VALUES)  # he-il falls back to he
    assert hebrew["lang"] == "he-il" or hebrew["lang"] == "he"
    assert hebrew["text"].startswith(HEBREW_HELLO + " Dana")
    with pytest.raises(MailError):
        await mail.compose(T, "helpdesk", "nope", ["en"], VALUES)


async def test_the_organizations_wording_wins_and_a_new_language_can_be_added(mail):
    await mail.save(
        T, "helpdesk", "resolved", "es", "Resuelto ({ticket})", "Hola, {subject} esta resuelto. {from_name}"
    )
    spanish = await mail.compose(T, "helpdesk", "resolved", ["es", "en"], VALUES)
    assert spanish["subject"] == "Resuelto (T-7)" and spanish["lang"] == "es"
    await mail.save(T, "helpdesk", "resolved", "en", "Done ({ticket})", "Done. {from_name}")
    assert (await mail.compose(T, "helpdesk", "resolved", ["en"], VALUES))["subject"] == "Done (T-7)"
    overview = await mail.overview(T, "helpdesk", "en", "he")
    resolved = next(e for e in overview.emails if e.key == "resolved")
    languages = {row.lang: (row.custom, row.shipped) for row in resolved.languages}
    assert languages == {"en": (True, True), "he": (False, True), "es": (True, True)}  # es ships too, and was edited
    await mail.reset(T, "helpdesk", "resolved", "en")  # back to what ships
    assert (await mail.compose(T, "helpdesk", "resolved", ["en"], VALUES))["subject"].startswith("Your request")


async def test_only_known_words_and_codes_are_saved(mail):
    with pytest.raises(MailError, match="Unknown words"):
        await mail.save(T, "helpdesk", "resolved", "en", "x {nope}", "y")
    with pytest.raises(MailError, match="short code"):
        await mail.save(T, "helpdesk", "resolved", "English", "x", "y")
    with pytest.raises(MailError, match="no email called"):
        await mail.save(T, "helpdesk", "ghost", "en", "x", "y")


async def test_values_are_plain_text_one_line_subjects_and_never_filled_twice(mail):
    values = {**VALUES, "name": "Dana {ticket}", "subject": "Hi\r\nBcc: evil@example.test"}
    done = await mail.compose(T, "helpdesk", "confirmation", ["en"], values)
    assert "\n" not in done["subject"] and done["subject"].count("(T-7)") == 1
    assert "Hello Dana {ticket}," in done["text"]  # names with {braces} aren't filled again


async def test_the_workflow_steps_pick_the_language(mail):
    context = ActionContext(T, "r", "s", None, None)
    language = MailLanguageAction(mail)
    assert await language.run(context, {"vars": {"language": "HE_IL"}, "default_lang": "en"}) == {"lang": "he-il"}
    assert await language.run(context, {"vars": {"language": "???"}, "default_lang": "es"}) == {"lang": "es"}
    assert await language.run(context, {"vars": "not an object"}) == {"lang": "en"}
    compose = MailComposeAction(mail)
    extra = {"reply": "Hi", "ticket": "T-7", "subject": "S", "from_name": "A"}
    asked = {"system": "helpdesk", "email": "reply", "vars": {"language": "he"}, "extra": extra}
    plain = await compose.run(context, asked)  # Hebrew ships but isn't active: main language
    assert plain["subject"] == "Re: S (T-7)"
    sent = await compose.run(context, {**asked, "second_lang": "he"})
    assert sent["subject"].startswith("\u05ea\u05e9\u05d5\u05d1\u05d4") and "Hi" in sent["text"]
    with pytest.raises(ActionError, match="needs system and email"):
        await compose.run(context, {})


async def test_shipped_wording_is_used_only_in_the_active_languages(mail):
    plain, _ = await mail.resolve(T, "helpdesk", "resolved", ["fr", "en"], {"en"})  # French ships, but is not active
    assert plain["subject"].startswith("Your request")
    french, lang = await mail.resolve(T, "helpdesk", "resolved", ["fr", "en"], {"fr", "en"})
    assert lang == "fr" and french["subject"].startswith("Votre demande")
    await mail.save(T, "helpdesk", "resolved", "fr", "Termine ({ticket})", "Fini.")  # the tenant's own always counts
    own, lang = await mail.resolve(T, "helpdesk", "resolved", ["fr", "en"], {"en"})
    assert lang == "fr" and own["subject"].startswith("Termine")
    seen = await mail.overview(T, "helpdesk", "de", "")  # main German, no second: German, then English
    resolved = next(e for e in seen.emails if e.key == "resolved")
    assert [row.lang for row in resolved.languages] == ["de", "en", "fr"]  # fr exists as the tenant's own
