"""Live smoke test of keyless connectors: each first list or read action is called for real and must match its YAML.
Off by default: SOUL_LIVE_TESTS=1. Run rarely and niced."""

import asyncio
import os

import httpx
import pytest

from app.connectors.catalog import ConnectorCatalog
from app.connectors.http_action import HttpAction
from app.engine.actions import ActionContext
from app.services.connection_test import TypedSecret

pytestmark = pytest.mark.skipif(
    not os.environ.get("SOUL_LIVE_TESTS"), reason="set SOUL_LIVE_TESTS=1 to call real services"
)

# connector -> (action, params): harmless public questions
CALLS = {
    "vies": ("check_vat", {"country": "DE", "number": "811128135"}),
    "gleif": ("search_by_name", {"name": "Deutsche Bank AG", "limit": 2}),
    "openfda": ("drug_labels", {"search": "openfda.generic_name:ibuprofen", "limit": 1}),
    "rxnorm": ("find_drug", {"name": "ibuprofen"}),
    "dailymed": ("search_labels", {"name": "ibuprofen", "limit": 1}),
    "clinicaltrials": ("search_studies", {"condition": "asthma", "limit": 1}),
    "pubmed": ("search", {"query": "asthma", "limit": 2}),
    "npi_registry": ("search_providers", {"last_name": "Smith", "state": "NY", "limit": 1}),
    "who_gho": ("find_indicators", {"words": "life expectancy"}),
    "open_food_facts": ("get_product", {"barcode": "3017620422003"}),
    "wikipedia": ("search", {"query": "Tel Aviv", "limit": 2}),
    "worldbank": ("indicator", {"country": "IL", "indicator": "SP.POP.TOTL", "date": "2020", "limit": 1}),
    "nws": ("point", {"lat": 40.7128, "lon": -74.006}),
    "openalex": ("search_works", {"search": "asthma", "limit": 1}),
    "crossref": ("search_works", {"query": "asthma", "limit": 1}),
    "europepmc": ("search", {"query": "asthma", "limit": 1}),
    "opensky": ("states", {"lamin": 32.0, "lomin": 34.0, "lamax": 32.2, "lomax": 34.2}),
    "languagetool": ("check", {"text": "This are a test.", "language": "en-US"}),
    "hackernews": ("search", {"query": "python", "limit": 2}),
}


@pytest.mark.parametrize("connector", sorted(CALLS))
async def test_a_public_service_still_answers_as_the_yaml_says(connector):
    catalog = ConnectorCatalog(httpx.AsyncClient()).load()
    manifest = catalog.manifests.get(connector)
    if manifest is None:
        pytest.skip("no such connector")
    name, params = CALLS[connector]
    spec = manifest.actions[name]
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        result = await HttpAction(manifest, name, spec, client).run(
            ActionContext("t", "live", "s", None, TypedSecret({})), params
        )
    await asyncio.sleep(1)  # be kind to free services
    value = result.get("value", result.get("body"))
    assert value not in (None, "", [], {}), f"{connector}.{name} answered with nothing"
    if spec.returns == "list":
        assert isinstance(value, list) and value, f"{connector}.{name} should list something"
        first = value[0]
        if isinstance(first, dict) and spec.item_fields:
            assert set(spec.item_fields) & set(first), (
                f"{connector}.{name}: none of item_fields found in {list(first)[:8]}"
            )
