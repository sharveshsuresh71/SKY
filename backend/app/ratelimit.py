"""Rate limiting shared across API instances.

With REDIS_URL set, counters live in Redis so every instance sees the same
count. Without it (development, single process), counters live in memory.
Fixed windows: a client can make up to `max_hits` requests per window, and the
window resets on the boundary. This is simple and predictable for quotas."""

import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import HTTPException, Request, status

from app.config import settings

_hits: dict[str, deque] = defaultdict(deque)
_lock = Lock()
_redis_client = None


def configure_redis(client) -> None:
    """Inject a Redis client (used by tests and the app factory)."""
    global _redis_client
    _redis_client = client


def _client():
    global _redis_client
    if _redis_client is None and settings.redis_url:
        from redis import Redis

        _redis_client = Redis.from_url(settings.redis_url, socket_timeout=2)
    return _redis_client


def _deny() -> None:
    raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many requests. Please wait and try again.")


def limit(key: str, max_hits: int, window_seconds: int) -> None:
    if not settings.rate_limits_enabled:
        return
    client = _client()
    if client is not None:
        window = int(time.time() // window_seconds)
        redis_key = f"sky:rl:{key}:{window}"
        count = client.incr(redis_key)
        if count == 1:
            client.expire(redis_key, window_seconds)
        if count > max_hits:
            _deny()
        return
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and now - q[0] > window_seconds:
            q.popleft()
        if len(q) >= max_hits:
            _deny()
        q.append(now)


def client_key(request: Request, scope: str) -> str:
    ip = request.client.host if request.client else "unknown"
    return f"{scope}:{ip}"
