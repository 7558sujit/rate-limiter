import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app import limiter
from app.config import settings
from app.main import app

ADMIN = {"X-Admin-Token": settings.admin_token}


def make_rule(**kw):
    base = dict(id=uuid.uuid4().hex, algorithm="sliding_window", limit=50,
                window_seconds=60, burst=0)
    return SimpleNamespace(**{**base, **kw})


def burst(rule, n, instances=2):
    async def run():
        clients = [limiter.connect(settings.redis_url) for _ in range(instances)]
        out = await asyncio.gather(*(limiter.hit(clients[i % instances], rule, 1) for i in range(n)))
        for c in clients:
            await c.aclose()
        return out
    return asyncio.run(run())


@pytest.mark.parametrize("algorithm,extra,expected", [
    ("sliding_window", 0, 50), ("token_bucket", 10, 60)])
def test_no_over_admission_under_concurrency(algorithm, extra, expected):
    # a very long window keeps token refill from affecting the count
    rule = make_rule(algorithm=algorithm, burst=extra, window_seconds=86_400)
    assert sum(d.allowed for d in burst(rule, 300)) == expected


@pytest.mark.parametrize("algorithm", ["sliding_window", "token_bucket"])
def test_quota_recovers(algorithm):
    rule = make_rule(algorithm=algorithm, limit=2, window_seconds=1)
    results = burst(rule, 3)
    blocked = [d for d in results if not d.allowed]
    assert len(blocked) == 1 and 0 < blocked[0].retry_after_ms <= 1000
    asyncio.run(asyncio.sleep(1.1))
    assert burst(rule, 1)[0].allowed


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


def setup_client(api, **rule):
    tier = uuid.uuid4().hex
    body = {"tier": tier, "route": "*", "limit": 5, "window_seconds": 60, **rule}
    assert api.put("/admin/rules", json=body, headers=ADMIN).status_code == 200
    key = api.post("/admin/clients", json={"name": "t", "tier": tier}, headers=ADMIN).json()["api_key"]
    return tier, {"X-API-Key": key}


def test_429_is_structured(api):
    _, auth = setup_client(api, limit=1)
    assert api.post("/check", json={"route": "/a"}, headers=auth).status_code == 200
    r = api.post("/check", json={"route": "/a"}, headers=auth)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert int(r.headers["Retry-After"]) >= 1


def test_route_quota_covers_subpaths(api):
    tier, auth = setup_client(api, limit=100)
    api.put("/admin/rules", headers=ADMIN, json={
        "tier": tier, "route": "/reports", "limit": 1, "window_seconds": 60})
    check = lambda route: api.post("/check", json={"route": route}, headers=auth).status_code
    assert [check("/reports"), check("//reports/42"), check("/other")] == [200, 429, 200]


def test_concurrent_http_requests(api):
    _, auth = setup_client(api, limit=10)
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(
            lambda _: api.post("/check", json={"route": "/a"}, headers=auth).status_code, range(60)))
    assert codes.count(200) == 10 and codes.count(429) == 50


def test_auth_and_validation(api):
    assert api.post("/check", json={"route": "/a"}).status_code == 401
    assert api.post("/admin/clients", json={"name": "x", "tier": "y"}).status_code == 401
    bad = {"tier": "t", "route": "*", "limit": 0, "window_seconds": 1}
    assert api.put("/admin/rules", json=bad, headers=ADMIN).status_code == 422


def test_gateway_forwards_without_leaking_key(api):
    _, auth = setup_client(api)
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), key=req.headers.get("x-api-key"))
        return httpx.Response(200, json={"ok": True})

    app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    r = api.get("/gateway/items?x=1&x=2", headers=auth)
    assert r.json() == {"ok": True} and r.headers["X-RateLimit-Remaining"] == "4"
    assert seen["url"].endswith("/items?x=1&x=2") and seen["key"] is None
