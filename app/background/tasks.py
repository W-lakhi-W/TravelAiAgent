"""Background tasks that delegate to existing application services."""

import asyncio
import logging
import sys
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update

from app.background.celery_app import celery_app
from app.core.config import Settings, get_settings
from app.db.database import Database
from app.db.models import BackgroundJob, OutboxEvent, Trip

logger = logging.getLogger(__name__)


def _run(coro):
    """Run one task with an isolated loop and task-owned async resources."""
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            return runner.run(coro)
    return asyncio.run(coro)


async def _set_job(job_id: UUID, **values) -> bool:
    database = Database(get_settings())
    try:
        async with database.session_factory() as session:
            job = await session.get(BackgroundJob, job_id, with_for_update=True)
            if job is None or job.status in {"completed", "cancelled"}:
                return False
            for key, value in values.items():
                setattr(job, key, value)
            await session.commit()
            return True
    finally:
        await database.dispose()


async def _claim_job(job_id: UUID, task_id: str) -> bool:
    """Atomically claim queued/retrying work so duplicate deliveries cannot run it twice."""
    database = Database(get_settings())
    try:
        async with database.session_factory() as session:
            result = await session.execute(
                update(BackgroundJob)
                .where(
                    BackgroundJob.id == job_id,
                    BackgroundJob.status.in_(("queued", "retrying")),
                )
                .values(
                    status="running",
                    progress=10,
                    started_at=datetime.now(UTC),
                    task_identifier=task_id,
                )
            )
            await session.commit()
            return result.rowcount == 1
    finally:
        await database.dispose()


@celery_app.task(bind=True, name="app.background.tasks.ping_task", max_retries=0)
def ping_task(self):
    """Small local operational check used to verify a worker can execute tasks."""
    return {"status": "ok", "task_id": self.request.id}


@celery_app.task(
    bind=True,
    name="app.background.tasks.generate_itinerary",
    acks_late=True,
    max_retries=2,
    autoretry_for=(TimeoutError, ConnectionError),
    retry_backoff=True,
    retry_jitter=True,
    retry_backoff_max=60,
)
def generate_itinerary(self, job_id: str, user_id: str, trip_id: str):
    """Generate using the existing itinerary graph and its transactional persistence node."""

    async def execute():
        job_uuid = UUID(job_id)
        if not await _claim_job(job_uuid, self.request.id):
            return {"status": "already_finished"}
        app = None
        try:
            from app.main import create_app

            config = Settings()
            app = create_app(config)
            async with app.router.lifespan_context(app):
                async with app.state.database.session_factory() as session:
                    trip = await session.scalar(
                        select(Trip).where(Trip.id == UUID(trip_id), Trip.user_id == UUID(user_id))
                    )
                    if trip is None or not (trip.planning_data or {}).get("request"):
                        raise ValueError("Trip planning requirements are unavailable")
                await _set_job(job_uuid, progress=40)
                result = await app.state.itinerary_planner.regenerate(
                    user_id=UUID(user_id), trip_id=UUID(trip_id)
                )
            await _set_job(
                job_uuid, status="completed", progress=100, completed_at=datetime.now(UTC)
            )
            logger.info(
                "Background itinerary completed",
                extra={"task_id": self.request.id, "job_id": job_id, "resource_id": trip_id},
            )
            return {"status": "completed", "version": result.version}
        except Exception as exc:
            retry_count = self.request.retries
            if isinstance(exc, (TimeoutError, ConnectionError)) and retry_count < self.max_retries:
                await _set_job(job_uuid, status="retrying", retry_count=retry_count + 1)
                raise
            await _set_job(
                job_uuid,
                status="failed",
                progress=100,
                error_code="itinerary_generation_failed",
                safe_error_message="Itinerary generation failed. Try again later.",
                completed_at=datetime.now(UTC),
                retry_count=retry_count,
            )
            logger.warning(
                "Background itinerary failed",
                extra={"task_id": self.request.id, "job_id": job_id, "failure": type(exc).__name__},
            )
            raise

    return _run(execute())


@celery_app.task(
    bind=True,
    name="app.background.tasks.dispatch_outbox",
    max_retries=3,
    retry_backoff=True,
    retry_jitter=True,
)
def dispatch_outbox(self):
    """Publish pending outbox records; the database remains authoritative."""

    async def execute():
        database = Database(get_settings())
        try:
            async with database.session_factory() as session:
                events = (
                    await session.scalars(
                        select(OutboxEvent)
                        .where(OutboxEvent.status == "pending")
                        .order_by(OutboxEvent.created_at)
                        .with_for_update(skip_locked=True)
                        .limit(100)
                    )
                ).all()
                for event in events:
                    try:
                        if event.event_type == "itinerary.generate":
                            celery_app.send_task(
                                "app.background.tasks.generate_itinerary",
                                kwargs=event.payload,
                                task_id=str(event.id),
                                queue="ai_tasks",
                            )
                        elif event.event_type == "booking.reconcile":
                            celery_app.send_task(
                                "app.background.tasks.reconcile_booking",
                                kwargs=event.payload,
                                task_id=str(event.id),
                                queue="booking_tasks",
                            )
                        else:
                            event.status = "ignored"
                            continue
                        event.status = "dispatched"
                        event.dispatched_at = datetime.now(UTC)
                        event.dispatch_attempts += 1
                    except Exception as exc:
                        event.dispatch_attempts += 1
                        event.last_error_code = type(exc).__name__[:80]
                await session.commit()
                return {"dispatched": sum(item.status == "dispatched" for item in events)}
        finally:
            await database.dispose()

    return _run(execute())


@celery_app.task(
    bind=True,
    name="app.background.tasks.reconcile_booking",
    max_retries=2,
    autoretry_for=(TimeoutError, ConnectionError),
    retry_backoff=True,
    retry_jitter=True,
)
def reconcile_booking(self, user_id: str, booking_id: str, job_id: str | None = None):
    """Run the existing supplier-state reconciliation; never create a booking."""

    async def execute():
        from app.main import create_app
        from app.services.booking_execution import BookingReconciliationService

        if job_id and not await _claim_job(UUID(job_id), self.request.id):
            return {"status": "already_finished"}
        try:
            app = create_app(Settings())
            async with app.router.lifespan_context(app):
                async with app.state.database.session_factory() as session:
                    result = await BookingReconciliationService(
                        session, app.state.providers
                    ).reconcile(UUID(user_id), UUID(booking_id))
            if job_id:
                await _set_job(
                    UUID(job_id),
                    status="completed",
                    progress=100,
                    completed_at=datetime.now(UTC),
                )
            return result
        except Exception as exc:
            retryable = isinstance(exc, (TimeoutError, ConnectionError))
            if job_id and retryable and self.request.retries < self.max_retries:
                await _set_job(
                    UUID(job_id),
                    status="retrying",
                    retry_count=self.request.retries + 1,
                )
                raise
            if job_id:
                await _set_job(
                    UUID(job_id),
                    status="failed",
                    progress=100,
                    error_code="booking_reconciliation_failed",
                    safe_error_message="Booking status could not be reconciled. Try again later.",
                    completed_at=datetime.now(UTC),
                )
            raise

    return _run(execute())


@celery_app.task(
    bind=True,
    name="app.background.tasks.maintain_conversation_memory",
    max_retries=2,
    autoretry_for=(TimeoutError, ConnectionError),
    retry_backoff=True,
    retry_jitter=True,
)
def maintain_conversation_memory(self, user_id: str, conversation_id: str):
    """Load the owned conversation and use existing consent-aware maintenance rules."""

    async def execute():
        from app.db.models import Message
        from app.main import create_app

        app = create_app(Settings())
        async with app.router.lifespan_context(app):
            async with app.state.database.session_factory() as session:
                message = await session.scalar(
                    select(Message)
                    .where(Message.conversation_id == UUID(conversation_id), Message.role == "user")
                    .order_by(Message.created_at.desc(), Message.id.desc())
                    .limit(1)
                )
                if message is None:
                    return {"status": "skipped"}
                user_message = message.content
                graph = app.state.agent_graph
                await graph.memory_maintenance.after_turn(
                    session,
                    user_id=UUID(user_id),
                    conversation_id=UUID(conversation_id),
                    user_message=user_message,
                )
        return {"status": "completed", "task_id": self.request.id}

    return _run(execute())
