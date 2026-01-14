"""Rate limiting for demo session creation.

Uses Redis to track IP-based rate limits. Falls back to allowing requests
if Redis is unavailable to avoid blocking legitimate demo users.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = logging.getLogger(__name__)

# Rate limit: 1 demo session per IP per minute
DEMO_RATE_LIMIT_SECONDS = 60


def get_redis_client():  # noqa: ANN201
    """Get a Redis client connection.

    Returns:
        Redis client if available, None otherwise.
    """
    import redis  # noqa: PLC0415

    try:
        redis_url = getattr(settings, "DEMO_REDIS_URL", "redis://localhost:6379/0")
        return redis.from_url(redis_url, decode_responses=True)
    except redis.RedisError:
        logger.warning("Could not connect to Redis for demo rate limiting")
        return None


def get_client_ip(request: HttpRequest) -> str:
    """Extract client IP address from request.

    Checks X-Forwarded-For header for proxied requests,
    falls back to REMOTE_ADDR.

    Args:
        request: The HTTP request object.

    Returns:
        Client IP address string.
    """
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        # Take the first IP in the chain (original client)
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def check_demo_rate_limit(ip: str) -> bool:
    """Check if an IP is allowed to create a demo session.

    Uses Redis SETNX with TTL to implement sliding window rate limiting.
    If Redis is unavailable, allows the request (fail-open for demo UX).

    Args:
        ip: Client IP address.

    Returns:
        True if allowed, False if rate limited.
    """
    client = get_redis_client()
    if client is None:
        # Fail open - allow demo if Redis unavailable
        logger.warning("Redis unavailable, allowing demo session without rate limit")
        return True

    key = f"demo_rate_limit:{ip}"

    try:
        # Try to set the key with NX (only if not exists) and EX (TTL)
        # If key already exists, this returns False
        result = client.set(key, "1", nx=True, ex=DEMO_RATE_LIMIT_SECONDS)
    except Exception:
        logger.exception("Redis error during rate limit check")
        # Fail open on Redis errors
        return True
    else:
        if result:
            logger.info("Demo rate limit check passed for IP %s", ip)
            return True
        logger.info("Demo rate limit exceeded for IP %s", ip)
        return False
