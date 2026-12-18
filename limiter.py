"""Atomic rate limiting. Each Lua script runs as one indivisible step in Redis,
and uses the Redis clock so that app instances with skewed clocks still agree."""
import uuid
from dataclasses import dataclass

from redis.asyncio import BlockingConnectionPool, Redis

SLIDING_WINDOW = """
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2]) * 1000000
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000000 + tonumber(t[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
local count = redis.call('ZCARD', KEYS[1])
if count < limit then
  redis.call('ZADD', KEYS[1], now, ARGV[3])
  redis.call('PEXPIRE', KEYS[1], math.ceil(window / 1000))
  return {1, limit - count - 1, 0}
end
-- if the limit was lowered, wait until enough old entries have expired
local e = redis.call('ZRANGE', KEYS[1], count - limit, count - limit, 'WITHSCORES')
return {0, 0, math.ceil((tonumber(e[2]) + window - now) / 1000)}
"""

TOKEN_BUCKET = """
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])  -- tokens per second
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local s = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(s[1]) or capacity
local ts = tonumber(s[2]) or now
tokens = math.min(capacity, tokens + math.max(0, now - ts) * rate)
local allowed, retry = 0, 0
if tokens >= 1 then
  allowed, tokens = 1, tokens - 1
else
  retry = math.ceil((1 - tokens) / rate * 1000)
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', KEYS[1], math.ceil(capacity / rate) + 1)
return {allowed, math.floor(tokens), retry}
"""


@dataclass
class Decision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_ms: int


async def hit(redis, rule, client_id: int) -> Decision:
    key = f"rl:{rule.algorithm}:{rule.id}:{client_id}"
    if rule.algorithm == "token_bucket":
        cap = rule.limit + rule.burst
        res = await redis.eval(TOKEN_BUCKET, 1, key, cap, rule.limit / rule.window_seconds)
    else:
        cap = rule.limit
        res = await redis.eval(SLIDING_WINDOW, 1, key, cap, rule.window_seconds, uuid.uuid4().hex)
    return Decision(bool(res[0]), cap, int(res[1]), int(res[2]))


def connect(url: str) -> Redis:
    """A blocking pool makes a burst wait for a free connection instead of erroring."""
    pool = BlockingConnectionPool.from_url(url, max_connections=50, timeout=2, socket_timeout=1)
    return Redis.from_pool(pool)
