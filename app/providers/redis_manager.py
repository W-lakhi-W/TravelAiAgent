"""Application-owned Redis pool with bounded timeouts and graceful health checks."""

import logging

from fastapi import Request
from redis.asyncio import ConnectionPool, Redis

from app.core.config import Settings

logger = logging.getLogger(__name__)


class RedisConnectionManager:
    """Own a single async Redis pool per API process."""

    def __init__(self, settings: Settings) -> None:
        tls_options = (
            {"ssl_ca_certs": settings.redis_ssl_ca_certs}
            if settings.redis_url.startswith("rediss://") and settings.redis_ssl_ca_certs
            else {}
        )
        self.pool = ConnectionPool.from_url(
            settings.redis_url,
            decode_responses=True,
            max_connections=settings.redis_max_connections,
            socket_connect_timeout=settings.redis_socket_timeout,
            socket_timeout=settings.redis_socket_timeout,
            health_check_interval=30,
            **tls_options,
        )
        self.client = Redis(connection_pool=self.pool)

    async def ping(self) -> bool:
        """Return false for an unavailable Redis without exposing connection data."""
        try:
            return bool(await self.client.ping())
        except Exception as exc:
            logger.warning("Redis health check failed", extra={"failure": type(exc).__name__})
            return False

    async def close(self) -> None:
        """Close the client and its shared pool."""
        await self.client.aclose()
        await self.pool.aclose()


def get_redis_manager(request: Request) -> RedisConnectionManager | None:
    """Resolve the app-owned Redis manager for route dependencies and test overrides."""
    return getattr(request.app.state, "redis_manager", None)
