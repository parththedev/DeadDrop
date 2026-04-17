# DeadDrop

A self-destructing message API. Messages are encrypted at rest, readable exactly once, and auto-expire after a configurable TTL even if unread.

Built as an exercise in coordinating state across two independent services (PostgreSQL and Redis), atomic operations via Lua scripting, and scheduled background cleanup.

## Stack

- **FastAPI** — async HTTP API
- **PostgreSQL 16** — durable storage for encrypted message content
- **Redis 7** — liveness tracking, TTL enforcement, rate limiting, abuse detection
- **Dramatiq** — background task execution
- **APScheduler** — periodic task scheduling
- **Alembic** — schema migrations
- **Fernet (cryptography)** — symmetric encryption
- **uv** — dependency management
- **Docker Compose** — local orchestration

## Architecture

The core design decision is a clean separation of concerns between Postgres and Redis:

| System | Role |
|--------|------|
| **Postgres** | Source of truth for encrypted message content. Durable, ACID. |
| **Redis** | Real-time liveness gate. Decides whether a message can still be read. |
| **Worker** | Janitor. Periodically deletes Postgres rows whose TTL has elapsed. |
| **Scheduler** | Triggers the worker on a cadence. Runs as a dedicated process. |

Redis is never used for message content — only for the flag that says "message X is still readable." When Redis deletes the flag (either via TTL expiry or atomic claim), the message becomes unreachable immediately, regardless of whether the Postgres row has been cleaned up yet.

### Message Lifecycle

```
CREATE
  rate-limit check (Redis INCR, fixed-window)
    → encrypt with Fernet
    → INSERT into postgres (encrypted content + created_at + ttl_seconds)
    → SET msg:live:{id} "1" EX {ttl}

READ
  burn-check (Redis EXISTS on abuse:burned:{ip})
    → atomic claim via Lua (GET+DEL in one op)
      → if claimed: SELECT from postgres, decrypt, DELETE row, clear misses
      → if not:     record miss, return 404

EXPIRE (unread)
  Redis TTL fires → key silently deleted → future reads return 404
  Postgres row is now orphaned; worker reclaims it on next cleanup run
```

### Why Redis, Specifically

Enforcing expiry in Postgres alone would require either:
- A constantly-running cleanup job (high load, still has a gap between TTL elapsing and cleanup running during which the message is readable).
- A check-on-read (`WHERE created_at + ttl_seconds * interval '1 second' > NOW()`) on every read path (works, but couples the read hot path to the expiry calculation).

Redis solves both: TTL is enforced natively in O(1), and the existence check on read is a single key lookup. Postgres doesn't need to know about expiry at all on the read path.

## Atomic Claim (Lua)

The read-once guarantee depends on `GET` and `DEL` executing atomically. Without this, two concurrent readers can both see the message as alive and both decrypt it. Redis executes Lua scripts atomically, so the claim is indivisible:

```lua
local key = KEYS[1]
local val = redis.call('GET', key)
if val then
    redis.call('DEL', key)
    return 1
end
return 0
```

Exactly one caller ever receives `1`. All others receive `0` and get a 404.

## Rate Limiting

Fixed-window counter per IP for message creation:

- `INCR rate:limit:{ip}` — atomic, creates key at 1 if absent.
- On `count == 1`, set window TTL (`EXPIRE key 60`). Only on first hit; setting it every time would slide the window forward indefinitely.
- If `count > CREATE_LIMIT` (5 req/min), reject with HTTP 429.

This is the simplest rate-limiting algorithm. A sliding-window log or sliding-window counter would be more accurate at window boundaries, but unnecessary for this project's scope.

## Burn Detection

IP-based brute-force defense on the read endpoint. Every read miss increments `abuse:misses:{ip}`. If misses exceed `MISS_THRESHOLD` (10) within `MISS_WINDOW` (5 min), `abuse:burned:{ip}` is set with its own TTL (`BURN_DURATION` = 1 hour). Burned IPs receive fake 404 responses on every read attempt, regardless of whether the message exists — the attacker can't distinguish real misses from burned state. Successful reads clear the miss counter.

## Background Cleanup

Redis handles real-time expiry, but Postgres rows for unread messages persist until explicitly deleted. A Dramatiq actor runs every 10 minutes (triggered by APScheduler) and executes:

```sql
DELETE FROM messages
WHERE created_at + (ttl_seconds * interval '1 second') < NOW()
```

The WHERE clause enforces correctness — the scheduler frequency is purely a data-hygiene knob. Running the worker more often reclaims space sooner; less often accumulates orphans. Neither affects whether a message is readable, since that's gated by Redis.

Scheduling and execution run as **separate processes** (`worker` and `scheduler` in `docker-compose.yml`). The scheduler's only job is to push tasks onto the queue on a cadence; the worker picks them up. This separation means scaling workers horizontally doesn't duplicate scheduled jobs.

## Known Race Condition

Between the atomic claim in Redis and the Postgres `SELECT` in the read path, the cleanup worker can in theory delete the row. This is handled defensively: if the `SELECT` returns nothing, the handler returns a clean 404 instead of crashing. The race is inherent to any system coordinating state across two independent services — it cannot be eliminated without distributed transactions, which are disproportionate for this project's scale.

## Endpoints

### `POST /api/message`
Create a self-destructing message.

**Request:**
```json
{
  "message": "your secret",
  "ttl_seconds": 86400
}
```

Constraints: `message` is 1–500 chars, `ttl_seconds` is 300–604800 (5 minutes to 7 days).

**Response:**
```json
{ "message_id": "uuid-here" }
```

**Errors:** `429` if rate limit exceeded.

### `GET /api/message/{message_id}`
Read and destroy a message.

**Response (first read):**
```json
{ "message": "your secret" }
```

**Response (already read, expired, never existed, or burned IP):**
```
HTTP 404
```

Note: all failure modes return the same response by design. The attacker cannot distinguish between them.

## Running Locally

```bash
cp .env.example .env    # fill in the vars below
docker compose up --build
docker compose exec api uv run alembic upgrade head
```

Required environment variables:

```
DATABASE_URL=postgresql+psycopg://user:pass@db:5432/deaddrop
REDIS_URL=redis://redis:6379/0
POSTGRES_USER=user
POSTGRES_PASSWORD=pass
POSTGRES_DB=deaddrop
FERNET_KEY=<generate with the snippet below>
```

Generate a Fernet key:
```python
from cryptography.fernet import Fernet
print(Fernet.generate_key().decode())
```

## Project Structure

```
app/
├── api/
│   ├── routes.py      # FastAPI endpoints
│   └── schema.py      # Pydantic request/response models
├── core/
│   ├── config.py      # Pydantic Settings, env loading
│   └── database.py    # SQLAlchemy engine, session, models
├── worker/
│   ├── tasks.py       # Dramatiq actor: cleanup_expired_messages
│   └── scheduler.py   # APScheduler process that enqueues tasks
├── redis.py           # Redis client + all Redis operations
└── main.py            # FastAPI app entrypoint
alembic/               # DB migrations
docker-compose.yml     # api, worker, scheduler, db, redis
Dockerfile             # multi-stage build
```

## What This Project Is Not

- Not production-ready for a real secrets-sharing service. Real services need auth, audit logs, HSM-backed key management, hardened infra, far more testing, and a UI.
- Not horizontally scaled. Single API instance, single worker, single scheduler. Scaling requires ensuring only one scheduler runs (leader election or single-replica deployment).
- Not fully tested. Test coverage is a known gap.

## Notes

Built as a learning project focused on the interaction between Postgres and Redis, atomic operations in distributed systems, and scheduled background work. The interesting parts of the codebase are `app/redis.py` (Lua script + rate-limit patterns) and `app/api/routes.py` (lifecycle coordination).
