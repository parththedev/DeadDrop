from app.core.config import settings
import redis.asyncio as aioredis

redis_client: aioredis.Redis = aioredis.from_url(
    settings.REDIS_URL, decode_responses=True
)


def get_redis() -> aioredis.Redis:
    return redis_client


# ------ Helper Functions ------


async def register_message(
    r: aioredis.Redis, message_id: str, ttl_seconds: int
) -> None:
    """After mssg row created in psql, it is registered as positive in redis, expires after ttl, message will be unreachabe even though the row exists in psql db (cron job will take care of it)"""
    await r.set(f"msg:live:{message_id}", "1", ex=ttl_seconds)


# We need GET-then-DEL to be one atomic operation, to prevent race conditions

_LUA_SCRIPT = """
local key = KEYS[1]
local val = redis.call('GET', key)
if val then
    redis.call('DEL', key)
    return 1
end 
return 0
"""


async def claim_message(r: aioredis.Redis, message_id: str) -> bool:
    result = await r.eval(_LUA_SCRIPT, 1, f"msg:live:{message_id}")  # type:ignore
    return result == 1


# ------ Rate Limiting for mssg creation ------

CREATE_LIMIT = 5  # Max 5 mssg creation requests in 60 seconds window
CREATE_WINDOW = 60


async def rate_limit(r: aioredis.Redis, ip: str) -> bool:
    key = f"rate:limit:{ip}"
    count = await r.incr(key)
    if count == 1:
        await r.expire(key, CREATE_WINDOW)
    return count <= CREATE_LIMIT


# ------ Burn Detection : Ip based brute force reading attempts defence ------

MISS_THRESHOLD = 10
MISS_WINDOW = 300  # Track threshold over 5 mins
BURN_DURATION = 3600  # burned IPs get fake responses for 1 hour


async def record_miss(r: aioredis.Redis, ip: str) -> bool:
    key = f"abuse:misses:{ip}"
    count = await r.incr(key)
    if count == 1:
        await r.expire(key, MISS_WINDOW)
    if count >= MISS_THRESHOLD:
        await r.set(f"abuse:burned:{ip}", "1", ex=BURN_DURATION)
        await r.delete(key)
        return True
    return False


async def is_burned(r: aioredis.Redis, ip: str) -> bool:
    return await r.exists(f"abuse:burned:{ip}") == 1


async def clear_misses(r: aioredis.Redis, ip: str) -> None:
    await r.delete(f"abuse:misses:{ip}")
