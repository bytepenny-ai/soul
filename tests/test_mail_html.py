"""The HTML part of emails: the safe Markdown, direction, the cleaner for an organization's HTML wording, and the
mail steps that pass it on (non-English sample text is written as \\uXXXX)."""

import dataclasses

import httpx
import pytest

from app.config import Settings
from app.connectors.catalog import ConnectorCatalog
from app.domain.records import Tenant
from app.services.kv_service import KvService
from app.usecases.adapters import SlotAdapters
from app.usecases.catalog import UseCaseCatalog
from app.usecases.mail_html import MailHtml
from app.usecases.mail_markdown import MailMarkdown
from app.usecases.mail_templates import MailError, MailTemplates

T = "b" * 32
HEBREW = "\u05e9\u05dc\u05d5\u05dd \u05e2\u05d5\u05dc\u05dd"


@pytest.fixture
async def mail(storage, tmp_path):
    await storage.tenants.ensure(Tenant("T", id=T))
    kv = KvService(storage, dataclasses.replace(Settings(data_dir=tmp_path)))
    return MailTemplates(kv, UseCaseCatalog(ConnectorCatalog(httpx.AsyncClient()).load()).load())


def test_markdown_gives_paragraphs_marks_links_and_lists_and_no_tags():
    out = MailMarkdown.render(
        "Hi **Dana**,\nline two\n\nSee https://a.test/x?b=1&c=2. [docs](https://d.test)\n\n- one\n- *two*\n\n1. a\n2. b"
    )
    assert "<strong>Dana</strong>,<br>line two" in out and '<a href="https://a.test/x?b=1&amp;c=2"' in out
    assert (
        "</a>." in out and '<a href="https://d.test"' in out and "<ul" in out and "<em>two</em>" in out and "<ol" in out
    )
    hostile = MailMarkdown.render("<script>alert(1)</script> [x](javascript:alert(1)) <img src=x onerror=y>")
    assert "<script" not in hostile and "<img" not in hostile and "<a " not in hostile and "&lt;script&gt;" in hostile


def test_plain_drops_the_marks_and_a_backslash_keeps_one():
    assert (
        MailMarkdown.plain("Hi **Dana**, see [docs](https://d.test) and *it*")
        == "Hi Dana, see docs (https://d.test) and it"
    )
    assert "*not*" in MailMarkdown.render("\\*not\\*") and "<em>" not in MailMarkdown.render(
        MailMarkdown.literal("*x*")
    )


def test_direction_follows_the_choice_then_the_text_then_the_language():
    assert (
        MailHtml.direction("en", explicit="rtl") == "rtl" and MailHtml.direction("he", HEBREW, explicit="ltr") == "ltr"
    )
    assert MailHtml.direction("en", HEBREW + " ok") == "rtl" and MailHtml.direction("he", "hello there") == "ltr"
    assert MailHtml.direction("he") == "rtl" and MailHtml.direction("en") == "ltr"
    assert 'dir="rtl"' in MailHtml.wrap("<p>x</p>", "rtl") and "text-align:right" in MailHtml.wrap("<p>x</p>", "rtl")


def test_the_cleaner_keeps_safe_tags_and_styles_only():
    dirty = (
        '<div style="color:red;background:url(http://e/x);padding:4px"><script>bad()</script>'
        '<a href="javascript:1" onclick="x()">a</a><a href="https://ok.test">b</a><img src="http://e/i.png"><b>ok</b>'
        "<iframe src=x></iframe><form><input></form></div>"
    )
    clean = MailHtml.clean(dirty)
    assert "script" not in clean and "javascript" not in clean and "onclick" not in clean and "iframe" not in clean
    assert "url(" not in clean and "<img" in clean and "http://e" not in clean and 'href="https://ok.test"' in clean
    assert "color:red;padding:4px" in clean and "<b>ok</b>" in clean


def test_filling_html_escapes_values_and_shows_the_written_one_as_markdown():
    out = MailHtml.fill("<p>Hi {name}</p>{reply}", {"name": "<b>x</b>", "reply": "**r**"}, "reply")
    assert "&lt;b&gt;x&lt;/b&gt;" in out and "<strong>r</strong>" in out


async def test_an_email_has_text_html_and_a_direction(mail):
    values = {"reply": "Try **this**:\n\n- one\n- two", "ticket": "T-7", "subject": "Printer", "from_name": "Acme"}
    out = await mail.compose(T, "helpdesk", "reply", ["en"], values, rich="reply")
    assert "Try this:" in out["text"] and "**" not in out["text"] and "<strong>this</strong>" in out["html"]
    assert out["html"].startswith('<div dir="ltr"') and "<li>one</li>" in out["html"]
    he = await mail.compose(T, "helpdesk", "reply", ["he"], {**values, "reply": HEBREW}, rich="reply")
    assert 'dir="rtl"' in he["html"]
    forced = await mail.compose(
        T, "helpdesk", "reply", ["he"], {**values, "reply": HEBREW}, rich="reply", direction="ltr"
    )
    assert 'dir="ltr"' in forced["html"]
    plain = await mail.compose(
        T, "helpdesk", "confirmation", ["en"], {"name": "*Dana*", "ticket": "T-1", "subject": "s", "from_name": "A"}
    )
    assert "<em>" not in plain["html"] and "*Dana*" in plain["text"]  # a customer's own stars stay stars


async def test_an_organization_html_wording_is_cleaned_and_used(mail):
    html = '<div style="color:#036"><h1>{from_name}</h1>{reply}<script>x()</script></div>'
    await mail.save(T, "helpdesk", "reply", "en", "Re: {subject}", "{reply}\n\n{from_name}", html)
    out = await mail.compose(
        T,
        "helpdesk",
        "reply",
        ["en"],
        {"reply": "Hi **you**", "subject": "s", "ticket": "T-1", "from_name": "Acme"},
        rich="reply",
    )
    assert "<h1>Acme</h1>" in out["html"] and "<strong>you</strong>" in out["html"] and "script" not in out["html"]
    assert out["text"].startswith("Hi you")  # the text part still comes from text wording
    shown = await mail.overview(T, "helpdesk", "en")
    row = next(r for e in shown.emails if e.key == "reply" for r in e.languages if r.lang == "en")
    assert row.html.startswith("<div") and "script" not in row.html
    with pytest.raises(MailError, match="Unknown words"):
        await mail.save(T, "helpdesk", "reply", "en", "s", "t", "<p>{nope}</p>")


def test_the_preview_shows_the_markdown_or_the_html_wording_with_samples(mail):
    shown = mail.preview("Hi **you**", "", "", "en", ["reply"])
    assert "<strong>you</strong>" in shown and shown.startswith('<div dir="ltr"')
    custom = mail.preview("", "<h1>{from_name}</h1>{reply}", "", "he", ["reply", "from_name"])
    assert "<h1>Support</h1>" in custom and 'dir="rtl"' in custom


def test_every_mail_service_can_send_the_html_part():
    steps = SlotAdapters().slots["mail_out"]["send_rich"]
    assert set(steps) == set(SlotAdapters().slots["mail_out"]["send"])
    assert all(("html" in step["with"]) for step in steps.values())
