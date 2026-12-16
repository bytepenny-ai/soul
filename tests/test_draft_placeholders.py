"""The draft check flags leftover placeholders ("<owner>/pairing"), not HTML in messages."""

from app.domain.records import DEFAULT_TENANT_ID as T
from app.services.draft_check import DraftChecker
from tests.test_connection_test import client as soul_client  # noqa: F401  (the fixture)


async def test_a_placeholder_value_is_flagged_but_html_is_not(soul_client):  # noqa: F811
    checker = DraftChecker(soul_client.soul.storage, soul_client.soul.actions)
    draft = {
        "steps": [
            {
                "id": "get",
                "use": "http.request",
                "with": {"url": "https://api.github.com/repos/<owner>/pairing/issues"},
            },
            {
                "id": "say",
                "use": "agent.run",
                "with": {"model": "{{ input.model }}", "task": "Answer in <b>bold</b>: {{ steps.get.output }}"},
            },
        ]
    }
    problems = await checker.check(T, draft)
    flagged = [p for p in problems if "placeholder" in p]
    assert len(flagged) == 1 and "Step 1 (get): replace the placeholder <owner> in url" in flagged[0]
