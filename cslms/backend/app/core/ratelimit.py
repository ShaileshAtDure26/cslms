"""Fixed-window rate limiting (brute-force / flood protection).

Uses Valkey (shared across API replicas) when ``CSLMS_VALKEY_URL`` is set,
otherwise an in-process window (single-replica / tests). Failing open on a
Valkey outage is deliberate: availability of login beats a perfect limiter,
and account lockout still protects individual accounts.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from fastapi import Request

from app.core.config import get_settings
from app.core.errors import AppError

log = logging.getLogger("cslms.ratelimit")
_local: dict[str, tuple[int, int]] = {}
_client = None


class TooManyRequests(AppError):
    status, title = 429, "Too Many Requests"


def _valkey():
    global _client
    url = get_settings().valkey_url
    if not url:
        return None
    if _client is None:
        import redis.asyncio as redis
        _client = redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5)
    return _client


async def hit(key: str, limit: int, window: int) -> tuple[bool, int]:
    """Count one hit; return (allowed, seconds until the window resets)."""
    now = int(time.time())
    slot = now // window
    reset = (slot + 1) * window - now
    full = f"rl:{key}:{slot}"
    client = _valkey()
    if client is not None:
        try:
            n = await client.incr(full)
            if n == 1:
                await client.expire(full, window + 1)
            return n <= limit, reset
        except Exception:  # noqa: BLE001 — fail open, see module docstring
            log.warning("rate limiter backend unavailable; allowing request")
            return True, reset
    count, s = _local.get(key, (0, slot))
    count = count + 1 if s == slot else 1
    _local[key] = (count, slot)
    if len(_local) > 50_000:          # bound memory in a long-running single process
        _local.clear()
    return count <= limit, reset


def limiter(bucket: str, limit_setting: str, window: int = 60) -> Callable:
    """FastAPI dependency: limit per client IP for ``bucket``; limit read from settings at call time."""
    async def dep(request: Request) -> None:
        limit = int(getattr(get_settings(), limit_setting))
        ip = request.client.host if request.client else "unknown"
        allowed, reset = await hit(f"{bucket}:{ip}", limit, window)
        if not allowed:
            err = TooManyRequests(f"Too many requests; retry in {reset} s")
            err.headers = {"Retry-After": str(reset)}
            raise err
    return dep
