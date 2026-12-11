"""Focused checks for task registration and safe Redis fallback behavior."""

import pytest

from app.background import tasks  # noqa: F401
from app.background.celery_app import celery_app
from app.db.models import BackgroundJob, OutboxEvent
from app.providers.cache import RedisCache
from app.providers.redis_manager import RedisConnectionManager


class UnavailableRedis:
    async def ping(self):
        raise OSError("connection details must not leak")

    async def get(self, _key):
        raise OSError("redis unavailable")

    async def set(self, *_args, **_kwargs):
        raise OSError("redis unavailable")


@pytest.mark.asyncio
async def test_redis_health_failure_is_reported_without_raising(caplog):
    manager = object.__new__(RedisConnectionManager)
    manager.client = UnavailableRedis()

    assert await manager.ping() is False
    assert "connection details" not in caplog.text


@pytest.mark.asyncio
async def test_redis_cache_falls_back_to_origin_when_redis_is_down():
    cache = RedisCache(UnavailableRedis())
    calls = 0

    async def origin():
        nonlocal calls
        calls += 1
        return {"forecast": "available"}

    result = await cache.get_or_set("travel:cache:v1:test", 30, origin)
    assert result == {"forecast": "available"}
    assert calls == 1


def test_celery_tasks_use_json_and_register_expected_queues():
    assert celery_app.conf.accept_content == ["json"]
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.result_backend is None
    assert "app.background.tasks.generate_itinerary" in celery_app.tasks
    assert "app.background.tasks.dispatch_outbox" in celery_app.tasks


def test_job_and_outbox_models_have_database_idempotency_constraints():
    assert "uq_background_jobs_idempotency" in {
        item.name for item in BackgroundJob.__table__.constraints
    }
    assert "uq_outbox_events_event_key" in {item.name for item in OutboxEvent.__table__.constraints}
