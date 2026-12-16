"""Slot adapters: the neutral mail step becomes each mail service's own action."""

import httpx
import pytest

from app.connectors.catalog import ConnectorCatalog
from app.usecases.adapters import SlotAdapters
from app.usecases.catalog import UseCaseCatalog


@pytest.fixture
def connectors() -> ConnectorCatalog:
    return ConnectorCatalog(httpx.AsyncClient()).load()


STEP = {
    "id": "tell",
    "use": "mail_out.send",
    "connection": "c1",
    "when": {"value": "{{ input.x }}", "op": "not_empty"},
    "with": {
        "from_email": "help@acme.test",
        "from_name": "Acme Help",
        "reply_to": "answers@acme.test",
        "to": "{{ input.body.email }}",
        "subject": "{{ steps.w.output.subject }}",
        "text": "{{ steps.w.output.text }}",
    },
}


def adapted(connector: str, step: dict = STEP) -> dict:
    flow = {"steps": [{"id": "other", "use": "http.request", "with": {"url": "https://x.test"}}, step]}
    return SlotAdapters().apply(flow, {"mail_out": ("mail_out", connector)})["steps"][1]


def test_the_helpdesk_lists_the_mail_services_that_have_an_adapter(connectors):
    template = UseCaseCatalog(connectors).load().templates["helpdesk"]
    assert template.slots["mail_out"].connectors == SlotAdapters().connectors("mail_out")
    assert template.slots["mail_out"].connectors[0] == "brevo" and len(template.slots["mail_out"].connectors) == 6


@pytest.mark.parametrize("connector", SlotAdapters().connectors("mail_out"))
def test_each_service_gets_a_step_with_its_own_real_fields(connectors, connector):
    step = adapted(connector)
    manifest = connectors.get(connector)
    action = manifest.actions[step["use"].split(".", 1)[1]]
    assert set(step["with"]) <= set(action.params)  # only that service's fields
    assert {name for name, spec in action.params.items() if spec.required} <= set(step["with"])  # and all it needs
    assert step["connection"] == "c1" and step["when"] == STEP["when"] and step["id"] == "tell"
    assert step["with"]["to"] == "{{ input.body.email }}"  # run-time words pass through


def test_brevo_keeps_its_object_reply_to_and_the_others_their_own_shape():
    assert adapted("brevo")["with"]["reply_to"] == {"email": "answers@acme.test"}
    assert adapted("resend")["with"]["from"] == "Acme Help <help@acme.test>"
    assert adapted("resend")["with"]["reply_to"] == "answers@acme.test"
    assert "reply_to" not in adapted("sendgrid")["with"]  # no reply-to there: answers go to the sender


def test_an_empty_reply_to_and_name_are_left_out():
    bare = {**STEP, "with": {**STEP["with"], "reply_to": "", "from_name": ""}}
    assert "reply_to" not in adapted("brevo", bare)["with"] and "from_name" not in adapted("brevo", bare)["with"]
    assert adapted("mailgun", bare)["with"]["from"] == "<help@acme.test>"


def test_steps_of_other_slots_and_unknown_services_are_not_touched():
    flow = {"steps": [STEP]}
    assert SlotAdapters().apply(flow, {}) == flow
    with pytest.raises(ValueError):
        SlotAdapters().apply(flow, {"mail_out": ("mail_out", "slack")})
