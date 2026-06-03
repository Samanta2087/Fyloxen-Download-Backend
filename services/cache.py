import os
import json
import redis

# ── Connect to Redis (gracefully degrade if unavailable) ─────────────────────
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379")

try:
    redis_client = redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=2)
    redis_client.ping()
    print(f"✅ Redis connected: {REDIS_URL}")
except Exception as e:
    redis_client = None
    print(f"⚠️  Redis unavailable — caching disabled ({e})")


def get_cached(key: str) -> dict | None:
    """Retrieve a cached JSON value. Returns None on miss or Redis unavailable."""
    if not redis_client:
        return None
    try:
        value = redis_client.get(key)
        if value:
            return json.loads(value)
    except Exception:
        pass
    return None


def set_cached(key: str, data: dict, ttl: int = 3600) -> None:
    """Store a JSON value in Redis with TTL (seconds). Silently fails if Redis is down."""
    if not redis_client:
        return
    try:
        redis_client.setex(key, ttl, json.dumps(data))
    except Exception:
        pass


def delete_cached(key: str) -> None:
    """Delete a cache key."""
    if not redis_client:
        return
    try:
        redis_client.delete(key)
    except Exception:
        pass
