"""endpoint_pool.py, and the gateway using a route's several addresses."""

import httpx

from app.domain.gateway import ModelRoute
from app.domain.records import DEFAULT_TENANT_ID as T
from app.gateway.endpoint_pool import FAIL_SECONDS, EndpointPool
from app.gateway.gateway import AIGateway

URLS = ["http://n1/v1", "http://n2/v1", "http://n3/v1"]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_failed_address_rests_then_comes_back():
    clock = Clock()
    pool = EndpointPool(clock)
    pool.failed("http://n1/v1")
    assert pool.order(URLS) == ["http://n2/v1", "http://n3/v1", "http://n1/v1"]  # tried last, not dropped
    clock.now += FAIL_SECONDS + 1
    assert pool.order(URLS)[0] == "http://n1/v1"


def test_the_least_busy_goes_first_and_a_sticky_key_keeps_its_address():
    pool = EndpointPool()
    with pool.using("http://n1/v1"):
        assert pool.order(URLS)[0] == "http://n2/v1"
    first = pool.order(URLS, sticky="run-7:agent")[0]
    assert all(pool.order(URLS, sticky="run-7:agent")[0] == first for _ in range(5))
    picks = {pool.order(URLS, sticky=f"run-{n}:agent")[0] for n in range(30)}
    assert len(picks) == 3  # conversations spread over nodes
    pool.failed(first)
    assert pool.order(URLS, sticky="run-7:agent")[0] != first  # moves only when its node fails


async def test_the_gateway_moves_to_the_next_node_and_then_skips_the_dead_one(storage):
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "n1":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}], "usage": {}})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    gateway = AIGateway(storage, broker=None, http=http, limiter=None)
    route = ModelRoute(T, "qwen", "openai_compatible", "http://n1/v1", "q", extra_urls=["http://n2/v1"])
    await storage.gateway.save_route(route)
    body = {"model": "qwen", "messages": [{"role": "user", "content": "x"}]}
    assert (await gateway.complete(T, None, body))["model"] == "qwen"
    assert calls == ["n1", "n2"]
    await gateway.complete(T, None, body)
    assert calls == ["n1", "n2", "n2"]  # n1 resting: no second timeout
    saved = await storage.gateway.route(T, "qwen")
    assert saved.urls == ["http://n1/v1", "http://n2/v1"]
    await http.aclose()
