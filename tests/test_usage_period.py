"""One day's usage (app/routers/usage_period.py): the same `day` on the gateway, workflow and system totals."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.records import DEFAULT_TENANT_ID as T
from app.domain.runs import Run
from app.engine.metering import RunMeter
from tests.test_tenants import api  # noqa: F401 (the fixture: a Soul with the platform tenant)
from tests.test_workflow_usage import _step

PATHS = ("/api/gateway/usage", "/api/usage/workflows", "/api/systems/usage")


@pytest.mark.parametrize("path", PATHS)
async def test_a_day_is_one_day_and_bad_days_are_refused(api, path):  # noqa: F811
    assert (await api.get(path)).json()["days"] == 30
    assert (await api.get(path, params={"month": "2000-02"})).json()["days"] == 29
    assert (await api.get(path, params={"day": "2000-02-29"})).json()["days"] == 1
    for bad in ("2001-02-29", "yesterday", "1999-12-31", "9999-12-31"):
        assert (await api.get(path, params={"day": bad})).status_code == 422, bad


async def test_only_the_runs_started_that_day_count(api):  # noqa: F811
    storage, today = api.soul.storage, datetime.now(UTC)
    for name, when in (("today", today), ("before", today - timedelta(days=1))):
        run = Run(T, (await storage.workflows.add_version(T, name, {})).id, created_at=when)
        await storage.runs.add(run)
        await _step(storage, run, "a", 1)
        await RunMeter(storage).record(run, name)
    for name, when in (("today", today), ("before", today - timedelta(days=1))):
        found = (await api.get("/api/usage/workflows", params={"day": when.date().isoformat()})).json()
        assert [(w["workflow"], w["runs"]) for w in found["workflows"]] == [(name, 1)]
