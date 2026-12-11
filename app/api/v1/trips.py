"""Authenticated trip, itinerary, and budget management endpoints."""

from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_authenticated_user
from app.db.database import get_db_session
from app.db.models import BackgroundJob, OutboxEvent, User
from app.schemas.itinerary_planning import (
    ItineraryDayRegenerateRequest,
    ItineraryPatchRequest,
    ItineraryPlanRequest,
    ItineraryRegenerateRequest,
)
from app.services.itinerary_planner import ItineraryPlanningService

router = APIRouter(prefix="/trips", tags=["trips and itineraries"])


@router.post("/{trip_id}/itinerary/generate", status_code=status.HTTP_202_ACCEPTED)
async def queue_itinerary_generation(
    trip_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    """Queue itinerary generation for an owned trip with saved planning requirements."""
    if not request.app.state.settings.background_tasks_enabled:
        raise HTTPException(status_code=503, detail="Background processing is unavailable")
    trip = await _service(request).get_trip(user.id, trip_id)
    if trip is None:
        raise HTTPException(status_code=404, detail="Trip not found")
    if not (trip.planning_data or {}).get("request"):
        raise HTTPException(status_code=422, detail="Trip has no saved planning requirements")
    key = (idempotency_key or str(uuid4())).strip()
    if not key or len(key) > 160:
        raise HTTPException(status_code=422, detail="Invalid idempotency key")
    previous = await session.scalar(
        select(BackgroundJob).where(
            BackgroundJob.user_id == user.id,
            BackgroundJob.idempotency_key == key,
        )
    )
    if previous is not None:
        if previous.resource_type != "trip" or previous.resource_id != trip_id:
            raise HTTPException(status_code=409, detail="Idempotency key is already in use")
        return {"job_id": previous.id, "status": previous.status}
    job = BackgroundJob(
        user_id=user.id,
        task_type="itinerary.generate",
        status="queued",
        resource_type="trip",
        resource_id=trip_id,
        idempotency_key=key,
        progress=0,
    )
    session.add(job)
    await session.flush()
    event = OutboxEvent(
        event_key=f"itinerary.generate:{job.id}",
        event_type="itinerary.generate",
        payload={"job_id": str(job.id), "user_id": str(user.id), "trip_id": str(trip_id)},
        status="pending",
    )
    session.add(event)
    await session.commit()
    try:
        from app.background.celery_app import celery_app

        celery_app.send_task("app.background.tasks.dispatch_outbox", queue="maintenance_tasks")
    except Exception:
        # Beat will recover the committed event when Redis returns.
        pass
    response.headers["Location"] = f"/api/v1/jobs/{job.id}"
    return {"job_id": job.id, "status": "queued"}


def _service(request: Request) -> ItineraryPlanningService:
    service = getattr(request.app.state, "itinerary_planner", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Trip planning is unavailable")
    return service


def _trip_summary(trip: Any) -> dict[str, Any]:
    return {
        "id": trip.id,
        "name": trip.name,
        "origin": trip.origin,
        "destination": trip.destination,
        "departure_date": trip.departure_date,
        "return_date": trip.return_date,
        "travelers_count": trip.travelers_count,
        "currency": trip.currency,
        "estimated_budget": trip.estimated_budget,
        "status": trip.status,
    }


@router.post("/plan")
async def plan_trip(
    body: ItineraryPlanRequest,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    return await _service(request).plan(user_id=user.id, request=body)


@router.get("")
async def list_trips(
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    trips, total = await _service(request).list_trips(user.id, offset=offset, limit=limit)
    return {"items": [_trip_summary(trip) for trip in trips], "total": total}


@router.get("/{trip_id}")
async def get_trip(
    trip_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    trip = await _service(request).get_trip(user.id, trip_id)
    if trip is None:
        raise HTTPException(status_code=404, detail="Trip not found")
    return {
        **_trip_summary(trip),
        "budget": trip.budget_summary,
        "source_metadata": trip.source_metadata,
    }


@router.get("/{trip_id}/itinerary")
async def get_itinerary(
    trip_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    result = await _service(request).get_itinerary(user.id, trip_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Trip not found")
    trip, days = result
    return {
        "trip_id": trip.id,
        "version": max((day.version for day in days), default=0),
        "itinerary": days,
    }


@router.patch("/{trip_id}/itinerary")
async def modify_itinerary(
    trip_id: UUID,
    body: ItineraryPatchRequest,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    try:
        return await _service(request).modify(user_id=user.id, trip_id=trip_id, patch=body)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Trip not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{trip_id}/itinerary/regenerate")
async def regenerate_itinerary(
    trip_id: UUID,
    body: ItineraryRegenerateRequest,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    if body.trip_id != trip_id:
        raise HTTPException(status_code=422, detail="Trip IDs do not match")
    try:
        return await _service(request).regenerate(
            user_id=user.id, trip_id=trip_id, request=body.planning_request
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Trip not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{trip_id}/itinerary/days/{day_number}/regenerate")
async def regenerate_itinerary_day(
    trip_id: UUID,
    day_number: int,
    body: ItineraryDayRegenerateRequest,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    if body.trip_id != trip_id:
        raise HTTPException(status_code=422, detail="Trip IDs do not match")
    try:
        return await _service(request).regenerate(
            user_id=user.id,
            trip_id=trip_id,
            request=body.planning_request,
            day_number=day_number,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Trip not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{trip_id}/budget")
async def get_budget(
    trip_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    result = await _service(request).get_budget(user.id, trip_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Trip not found")
    return result


@router.get("/{trip_id}/research")
async def get_destination_research(
    trip_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    request: Request,
):
    trip = await _service(request).get_trip(user.id, trip_id)
    if trip is None:
        raise HTTPException(status_code=404, detail="Trip not found")
    return {
        "trip_id": trip.id,
        "destination": trip.destination,
        "source_metadata": trip.source_metadata or {},
    }
