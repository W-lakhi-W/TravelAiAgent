"""Celery application using JSON-only payloads and separate broker/cache databases."""

import ssl

from celery import Celery
from kombu import Queue

from app.core.config import get_settings

settings = get_settings()
celery_app = Celery(
    "travel_ai_agent",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend or None,
    include=["app.background.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_ignore_result=True,
    task_track_started=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_concurrency=settings.celery_worker_concurrency,
    task_soft_time_limit=settings.background_task_soft_time_limit,
    task_time_limit=settings.background_task_hard_time_limit,
    broker_connection_timeout=5,
    broker_connection_retry_on_startup=True,
    broker_use_ssl=(
        {
            "ssl_cert_reqs": ssl.CERT_REQUIRED,
            **(
                {"ssl_ca_certs": settings.redis_ssl_ca_certs} if settings.redis_ssl_ca_certs else {}
            ),
        }
        if settings.celery_broker_url.startswith("rediss://")
        else None
    ),
    broker_transport_options={"visibility_timeout": settings.background_task_hard_time_limit * 2},
    task_default_queue=settings.celery_task_default_queue,
    task_queues=tuple(
        Queue(name)
        for name in ("default", "ai_tasks", "booking_tasks", "payment_tasks", "maintenance_tasks")
    ),
    task_routes={
        "app.background.tasks.generate_itinerary": {"queue": "ai_tasks"},
        "app.background.tasks.reconcile_booking": {"queue": "booking_tasks"},
        "app.background.tasks.maintain_conversation_memory": {"queue": "maintenance_tasks"},
        "app.background.tasks.process_payment_webhook": {"queue": "payment_tasks"},
        "app.background.tasks.dispatch_outbox": {"queue": "maintenance_tasks"},
        "app.background.tasks.ping_task": {"queue": "default"},
    },
    beat_schedule={
        "dispatch-outbox-every-30-seconds": {
            "task": "app.background.tasks.dispatch_outbox",
            "schedule": 30.0,
        }
    },
)
