import hashlib
import math
import secrets
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from . import limiter
from .config import settings
from .models import Base, Client, Rule
from .schemas import CheckIn, ClientIn, RuleIn


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine = create_async_engine(settings.database_url, pool_size=10)
    async with engine.begin() as conn:
        # stops two instances creating tables at the same moment
        await conn.execute(text("SELECT pg_advisory_xact_lock(4242)"))
        await conn.run_sync(Base.metadata.create_all)
    app.state.db = async_sessionmaker(engine, expire_on_commit=False)
    app.state.redis = limiter.connect(settings.redis_url)
    app.state.http = httpx.AsyncClient(timeout=10)
    app.state.cache = {}
    yield
    await app.state.http.aclose()
    await app.state.redis.aclose()
    await engine.dispose()


app = FastAPI(title="Distributed Rate Limiter & API Gateway", lifespan=lifespan)


class APIError(HTTPException):
    def __init__(self, status, code, message, headers=None, **extra):
        super().__init__(status, {"code": code, "message": message, **extra}, headers)


@app.exception_handler(APIError)
async def api_error(_, exc: APIError):
    return JSONResponse({"error": exc.detail}, exc.status_code, exc.headers)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def require_admin(x_admin_token: str = Header("")):
    if not secrets.compare_digest(x_admin_token.encode(), settings.admin_token.encode()):
        raise APIError(401, "unauthorized", "Invalid admin token")


async def current_client(request: Request, x_api_key: str = Header("")) -> Client:
    async with request.app.state.db() as s:
        client = await s.scalar(select(Client).where(Client.key_hash == hash_key(x_api_key)))
    if not client:
        raise APIError(401, "invalid_api_key", "Missing or unknown API key")
    return client


async def find_rule(app: FastAPI, tier: str, route: str) -> Rule | None:
    """Longest matching route prefix wins; '*' is the fallback. Cached per tier."""
    cached = app.state.cache.get(tier)
    if not cached or cached[0] < time.monotonic():
        async with app.state.db() as s:
            rules = (await s.scalars(select(Rule).where(Rule.tier == tier))).all()
        cached = (time.monotonic() + settings.rule_cache_ttl, rules)
        app.state.cache[tier] = cached
    matches = [r for r in cached[1] if r.route in ("*", "/")
               or route == r.route or route.startswith(r.route + "/")]
    return max(matches, key=lambda r: 0 if r.route == "*" else len(r.route), default=None)


async def enforce(request: Request, client: Client, route: str) -> dict:
    rule = await find_rule(request.app, client.tier, route)
    if not rule:
        raise APIError(403, "no_rule", "No quota is configured for this route")
    try:
        d = await limiter.hit(request.app.state.redis, rule, client.id)
    except RedisError:  # fail closed
        raise APIError(503, "limiter_unavailable", "Rate limiter is unavailable")
    headers = {"X-RateLimit-Limit": str(d.limit), "X-RateLimit-Remaining": str(d.remaining)}
    if not d.allowed:
        headers["Retry-After"] = str(max(1, math.ceil(d.retry_after_ms / 1000)))
        raise APIError(429, "rate_limited", "Too many requests", headers,
                       retry_after_ms=d.retry_after_ms)
    return headers


def normalize(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise APIError(400, "bad_path", "Dot segments are not allowed")
    return "/" + "/".join(parts)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/admin/clients", status_code=201, dependencies=[Depends(require_admin)])
async def create_client(body: ClientIn, request: Request):
    key = secrets.token_urlsafe(32)
    async with request.app.state.db.begin() as s:
        s.add(Client(name=body.name, tier=body.tier, key_hash=hash_key(key)))
    return {"api_key": key, "tier": body.tier}  # the key is shown only once


@app.put("/admin/rules", dependencies=[Depends(require_admin)])
async def upsert_rule(body: RuleIn, request: Request):
    async with request.app.state.db.begin() as s:
        rule = await s.scalar(select(Rule).where(Rule.tier == body.tier, Rule.route == body.route))
        if not rule:
            rule = Rule()
            s.add(rule)
        for field, value in body.model_dump().items():
            setattr(rule, field, value)
    request.app.state.cache.pop(body.tier, None)  # other instances refresh after the TTL
    return body


@app.post("/check")
async def check(body: CheckIn, request: Request, response: Response,
                client: Client = Depends(current_client)):
    """For services that only need a yes/no decision."""
    response.headers.update(await enforce(request, client, normalize(body.route)))
    return {"allowed": True}


@app.api_route("/gateway/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def gateway(path: str, request: Request, client: Client = Depends(current_client)):
    route = normalize(path)
    limit_headers = await enforce(request, client, route)
    drop = {"host", "x-api-key", "connection", "content-length", "transfer-encoding",
            "accept-encoding"}
    try:
        upstream = await request.app.state.http.request(
            request.method, settings.upstream_url.rstrip("/") + route,
            params=request.query_params.multi_items(), content=await request.body(),
            headers={k: v for k, v in request.headers.items() if k not in drop})
    except httpx.HTTPError:
        raise APIError(502, "bad_gateway", "Upstream request failed", limit_headers)
    headers = dict(limit_headers)
    if "content-type" in upstream.headers:
        headers["content-type"] = upstream.headers["content-type"]
    return Response(upstream.content, upstream.status_code, headers)
