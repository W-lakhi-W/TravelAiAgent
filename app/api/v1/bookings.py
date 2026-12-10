"""Authenticated booking, reconciliation, passenger-profile and cancellation routes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import FlightBooking, HotelBooking, Passenger, User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.schemas.bookings import (
    CancellationConfirmation,
    FlightBookingCreate,
    HotelBookingCreate,
    PassengerProfileCreate,
)
from app.services.booking_execution import (
    BookingCancellationService,
    BookingReconciliationService,
    BookingStatusService,
    FlightBookingService,
    HotelBookingService,
    booking_read,
)

router = APIRouter(tags=["bookings"])
IdempotencyHeader = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=160)]


@router.post("/passengers")
async def create_passenger_profile(
    body: PassengerProfileCreate,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    passenger = Passenger(user_id=user.id, **body.model_dump())
    session.add(passenger)
    await session.commit()
    await session.refresh(passenger)
    return passenger


@router.get("/passengers")
async def list_passenger_profiles(
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    return list(
        await session.scalars(
            select(Passenger)
            .where(Passenger.user_id == user.id, Passenger.flight_booking_id.is_(None))
            .order_by(Passenger.created_at, Passenger.id)
        )
    )


@router.post("/flights/bookings")
async def create_flight_booking(
    body: FlightBookingCreate,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key: IdempotencyHeader,
):
    return await FlightBookingService(session, providers).create(
        user=user, request=body, idempotency_key=idempotency_key
    )


@router.post("/hotels/bookings")
async def create_hotel_booking(
    body: HotelBookingCreate,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key: IdempotencyHeader,
):
    return await HotelBookingService(session, providers, settings).create(
        user=user, request=body, idempotency_key=idempotency_key
    )


@router.get("/bookings")
async def list_bookings(
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    flights = list(
        await session.scalars(
            select(FlightBooking)
            .where(FlightBooking.user_id == user.id)
            .order_by(FlightBooking.created_at.desc())
        )
    )
    hotels = list(
        await session.scalars(
            select(HotelBooking)
            .where(HotelBooking.user_id == user.id)
            .order_by(HotelBooking.created_at.desc())
        )
    )
    return sorted(
        [booking_read(row, "flight") for row in flights]
        + [booking_read(row, "hotel") for row in hotels],
        key=lambda row: row["created_at"],
        reverse=True,
    )


@router.get("/bookings/{booking_id}")
async def get_booking(
    booking_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    return await BookingStatusService().get(session, user.id, booking_id)


@router.get("/bookings/{booking_id}/status")
async def get_booking_status(
    booking_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    return await BookingStatusService().get(session, user.id, booking_id)


@router.post("/bookings/{booking_id}/reconcile")
async def reconcile_booking(
    booking_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    return await BookingReconciliationService(session, providers).reconcile(user.id, booking_id)


@router.post("/bookings/{booking_id}/cancel")
async def preview_booking_cancellation(
    booking_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    return await BookingCancellationService(session, providers).preview(user.id, booking_id)


@router.post("/bookings/{booking_id}/cancel/confirm")
async def confirm_booking_cancellation(
    booking_id: UUID,
    body: CancellationConfirmation,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    return await BookingCancellationService(session, providers).confirm(
        user.id,
        booking_id,
        quote_id=body.quote_id,
        refund_amount=body.refund_amount,
        refund_currency=body.refund_currency,
        policy_fingerprint=body.policy_fingerprint,
    )
