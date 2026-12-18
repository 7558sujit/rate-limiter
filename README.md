# Distributed Rate Limiter & API Gateway

FastAPI, Redis (Lua), PostgreSQL, Docker. Two API instances share one quota.

## Run
    docker compose up --build

API docs: http://localhost:8000/docs

    # 1. create a rule
    curl -X PUT localhost:8000/admin/rules -H 'X-Admin-Token: change-me' \
      -H 'Content-Type: application/json' \
      -d '{"tier":"free","route":"*","limit":5,"window_seconds":60}'
    # 2. create a client (returns api_key)
    curl -X POST localhost:8000/admin/clients -H 'X-Admin-Token: change-me' \
      -H 'Content-Type: application/json' -d '{"name":"demo","tier":"free"}'
    # 3. call the gateway more than 5 times
    curl -i localhost:8000/gateway/items -H 'X-API-Key: <api_key>'

## Test
    docker compose up -d db redis
    # add ports 5432 and 6379 to those two services first
    pip install -r requirements.txt
    pytest

## Design decisions
| Choice | Why | Trade-off |
|---|---|---|
| Lua scripts | Check and update happen atomically | Script time blocks Redis |
| Sorted-set sliding log | Exact, no window-edge spike | Memory grows with the limit |
| Token bucket | O(1) memory, allows bursts | Less strict over short periods |
| Redis clock | No drift between instances | Depends on the Redis host's clock |
| 5 s rule cache | Fewer database reads | Rule changes take up to 5 s on other instances |
| Fail closed | No unlimited traffic if Redis is down | Redis outage blocks requests |

A `*` rule is one quota shared by all routes without a more specific rule.

## Before production
Alembic migrations, API key cache and revocation, TLS, Redis replication,
request size limits, metrics. Change the admin token.
