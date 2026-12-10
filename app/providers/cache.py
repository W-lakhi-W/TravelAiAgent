"""Small async cache interface with in-memory and Redis implementations."""

import asyncio
import json
import math
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar

from redis.asyncio import Redis

from app.providers.errors import ProviderRateLimited

T = TypeVar("T")


class AsyncCache(Protocol):
    """Async cache interface used by provider adapters."""

    async def get_or_set(
        self, key: str, ttl_seconds: int, factory: Callable[[], Awaitable[T]]
    ) -> T:
        """Return a cached object or compute and cache it."""


class RequestLimiter(Protocol):
    """Enforce a minimum gap between requests to a provider."""

    async def wait(
        self,
        key: str,
        minimum_interval: float,
        quota_windows: tuple[tuple[int, int], ...] = (),
    ) -> None:
        """Wait until a request is allowed."""


class LocalRequestLimiter:
    """Single-process request pacer. Use RedisRequestLimiter across workers."""

    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._windows: dict[tuple[str, int, int], deque[float]] = defaultdict(deque)

    async def wait(
        self,
        key: str,
        minimum_interval: float,
        quota_windows: tuple[tuple[int, int], ...] = (),
    ) -> None:
        """Pace requests and enforce rolling quotas in this process."""
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            wall_now = time.time()
            for limit, period_seconds in quota_windows:
                window = self._windows[(key, limit, period_seconds)]
                while window and wall_now - window[0] >= period_seconds:
                    window.popleft()
                if len(window) >= limit:
                    raise ProviderRateLimited(key, "Provider usage quota reached", retryable=False)
            delay = minimum_interval - (now - self._last.get(key, 0.0))
            if delay > 0:
                await asyncio.sleep(delay)
            if minimum_interval > 0:
                self._last[key] = loop.time()
            wall_now = time.time()
            for limit, period_seconds in quota_windows:
                self._windows[(key, limit, period_seconds)].append(wall_now)


class RedisRequestLimiter:
    """Distributed request pacer using Redis keys with millisecond TTLs."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def wait(
        self,
        key: str,
        minimum_interval: float,
        quota_windows: tuple[tuple[int, int], ...] = (),
    ) -> None:
        """Acquire a distributed time slot and atomically enforce rolling quotas."""
        if minimum_interval > 0:
            ttl_ms = max(1, math.ceil(minimum_interval * 1000))
            while not await self._redis.set(f"{key}:pace", "1", nx=True, px=ttl_ms):
                await asyncio.sleep(minimum_interval / 4)
        script = """
        redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
        local count = redis.call('ZCARD', KEYS[1])
        if count >= tonumber(ARGV[2]) then return 0 end
        redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
        redis.call('PEXPIRE', KEYS[1], ARGV[5])
        return 1
        """
        now_ms = int(time.time() * 1000)
        for limit, period_seconds in quota_windows:
            quota_key = f"{key}:quota:{period_seconds}"
            allowed = await self._redis.eval(
                script,
                1,
                quota_key,
                now_ms - period_seconds * 1000,
                limit,
                now_ms,
                f"{now_ms}:{uuid.uuid4().hex}",
                period_seconds * 1000,
            )
            if not allowed:
                raise ProviderRateLimited(key, "Provider usage quota reached", retryable=False)


class MemoryCache:
    """Process-local TTL cache for development and unit tests."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[float, Any]] = {}
        self._guard = asyncio.Lock()
        self._key_locks: dict[str, asyncio.Lock] = {}

    async def get_or_set(
        self, key: str, ttl_seconds: int, factory: Callable[[], Awaitable[T]]
    ) -> T:
        """Return a cached value while valid; concurrent misses are serialized."""
        async with self._guard:
            lock = self._key_locks.setdefault(key, asyncio.Lock())
        async with lock:
            item = self._items.get(key)
            now = asyncio.get_running_loop().time()
            if item is not None and item[0] > now:
                return item[1]
            value = await factory()
            if ttl_seconds > 0:
                self._items[key] = (now + ttl_seconds, value)
            return value


class RedisCache:
    """Redis-backed JSON TTL cache; cache failures fall back to the origin."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def get_or_set(
        self, key: str, ttl_seconds: int, factory: Callable[[], Awaitable[T]]
    ) -> T:
        """Return a cached Pydantic-compatible JSON value or populate it."""
        if ttl_seconds <= 0:
            return await factory()
        try:
            cached = await self._redis.get(key)
            if cached is not None:
                return json.loads(cached)
        except Exception:
            pass
        result = await factory()
        try:
            payload = json.dumps(result, separators=(",", ":"))
            await self._redis.set(key, payload, ex=ttl_seconds)
        except Exception:
            pass
        return result
