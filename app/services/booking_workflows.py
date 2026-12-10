"""Validated booking transitions and itinerary date rules."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    BookingStatusHistory,
    FlightBooking,
    FlightBookingStatus,
    FlightOffer,
    HotelBooking,
    HotelBookingStatus,
    HotelOffer,
    Itinerary,
    Trip,
)
from app.db.repositories import FlightBookingRepository, HotelBookingRepository

FLIGHT_TRANSITIONS: dict[FlightBookingStatus, frozenset[FlightBookingStatus]] = {
    FlightBookingStatus.PENDING: frozenset(
        {
            FlightBookingStatus.PRICE_VERIFICATION,
            FlightBookingStatus.BOOKING_IN_PROGRESS,
            FlightBookingStatus.FAILED,
        }
    ),
    FlightBookingStatus.PRICE_VERIFICATION: frozenset(
        {FlightBookingStatus.PAYMENT_PENDING, FlightBookingStatus.FAILED}
    ),
    FlightBookingStatus.PAYMENT_PENDING: frozenset(
        {FlightBookingStatus.BOOKING_IN_PROGRESS, FlightBookingStatus.FAILED}
    ),
    FlightBookingStatus.BOOKING_IN_PROGRESS: frozenset(
        {
            FlightBookingStatus.CONFIRMED,
            FlightBookingStatus.PAYMENT_PENDING,
            FlightBookingStatus.FAILED,
        }
    ),
    FlightBookingStatus.CONFIRMED: frozenset(
        {FlightBookingStatus.CANCELLATION_PENDING, FlightBookingStatus.MODIFICATION_PENDING}
    ),
    FlightBookingStatus.CANCELLATION_PENDING: frozenset(
        {FlightBookingStatus.CANCELLED, FlightBookingStatus.CONFIRMED, FlightBookingStatus.FAILED}
    ),
    FlightBookingStatus.MODIFICATION_PENDING: frozenset(
        {FlightBookingStatus.CONFIRMED, FlightBookingStatus.FAILED}
    ),
    FlightBookingStatus.FAILED: frozenset(),
    FlightBookingStatus.CANCELLED: frozenset(),
}

HOTEL_TRANSITIONS: dict[HotelBookingStatus, frozenset[HotelBookingStatus]] = {
    HotelBookingStatus.PENDING: frozenset(
        {
            HotelBookingStatus.PRICE_VERIFICATION,
            HotelBookingStatus.BOOKING_IN_PROGRESS,
            HotelBookingStatus.FAILED,
        }
    ),
    HotelBookingStatus.PRICE_VERIFICATION: frozenset(
        {HotelBookingStatus.PAYMENT_PENDING, HotelBookingStatus.FAILED}
    ),
    HotelBookingStatus.PAYMENT_PENDING: frozenset(
        {HotelBookingStatus.BOOKING_IN_PROGRESS, HotelBookingStatus.FAILED}
    ),
    HotelBookingStatus.BOOKING_IN_PROGRESS: frozenset(
        {HotelBookingStatus.CONFIRMED, HotelBookingStatus.FAILED}
    ),
    HotelBookingStatus.CONFIRMED: frozenset(
        {HotelBookingStatus.CANCELLATION_PENDING, HotelBookingStatus.MODIFICATION_PENDING}
    ),
    HotelBookingStatus.CANCELLATION_PENDING: frozenset(
        {HotelBookingStatus.CANCELLED, HotelBookingStatus.CONFIRMED, HotelBookingStatus.FAILED}
    ),
    HotelBookingStatus.MODIFICATION_PENDING: frozenset(
        {HotelBookingStatus.CONFIRMED, HotelBookingStatus.FAILED}
    ),
    HotelBookingStatus.FAILED: frozenset(),
    HotelBookingStatus.CANCELLED: frozenset(),
}


class InvalidTransition(ValueError):
    """Raised when a booking status change is not in its allowed transition graph."""


class OwnedRecordNotFound(LookupError):
    """Raised when a user cannot access a requested record."""


@asynccontextmanager
async def _transaction(session: AsyncSession):
    """Keep service operations atomic while respecting a caller-owned transaction."""
    transaction = session.begin_nested() if session.in_transaction() else session.begin()
    async with transaction:
        yield


class TripWorkflow:
    """Apply trip date rules and write related records in one transaction."""

    async def add_itinerary_day(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        trip_id: uuid.UUID,
        values: dict,
    ) -> Itinerary:
        async with _transaction(session):
            trip = await session.scalar(
                select(Trip).where(Trip.id == trip_id, Trip.user_id == user_id).with_for_update()
            )
            if trip is None:
                raise OwnedRecordNotFound("Trip not found")
            itinerary_date: date = values["date"]
            if itinerary_date < trip.departure_date or (
                trip.return_date is not None and itinerary_date > trip.return_date
            ):
                raise ValueError("Itinerary date must fall within the trip dates")
            itinerary = Itinerary(trip_id=trip.id, **values)
            session.add(itinerary)
            await session.flush()
        return itinerary

    async def update_trip_dates(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        trip_id: uuid.UUID,
        departure_date: date | None,
        return_date: date | None,
    ) -> Trip:
        async with _transaction(session):
            trip = await session.scalar(
                select(Trip).where(Trip.id == trip_id, Trip.user_id == user_id).with_for_update()
            )
            if trip is None:
                raise OwnedRecordNotFound("Trip not found")
            next_departure = departure_date if departure_date is not None else trip.departure_date
            next_return = return_date if return_date is not None else trip.return_date
            if next_return is not None and next_return < next_departure:
                raise ValueError("Return date cannot be before departure date")
            trip.departure_date = next_departure
            trip.return_date = next_return
            await session.flush()
        return trip


class BookingWorkflow:
    """Create pending bookings idempotently and validate all status transitions."""

    def __init__(self) -> None:
        self.flight_bookings = FlightBookingRepository()
        self.hotel_bookings = HotelBookingRepository()

    async def transition_flight(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        new_status: FlightBookingStatus,
        reason: str | None = None,
    ) -> FlightBooking:
        async with _transaction(session):
            booking = await self.flight_bookings.get_for_user(
                session, user_id, booking_id, for_update=True
            )
            if booking is None:
                raise OwnedRecordNotFound("Flight booking not found")
            previous = booking.booking_status
            if new_status not in FLIGHT_TRANSITIONS[previous]:
                raise InvalidTransition(
                    f"Cannot transition flight booking from {previous} to {new_status}"
                )
            booking.booking_status = new_status
            session.add(
                BookingStatusHistory(
                    flight_booking_id=booking.id,
                    previous_status=previous.value,
                    new_status=new_status.value,
                    reason=reason,
                )
            )
            await session.flush()
        return booking

    async def transition_hotel(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        new_status: HotelBookingStatus,
        reason: str | None = None,
    ) -> HotelBooking:
        async with _transaction(session):
            booking = await self.hotel_bookings.get_for_user(
                session, user_id, booking_id, for_update=True
            )
            if booking is None:
                raise OwnedRecordNotFound("Hotel booking not found")
            previous = booking.booking_status
            if new_status not in HOTEL_TRANSITIONS[previous]:
                raise InvalidTransition(
                    f"Cannot transition hotel booking from {previous} to {new_status}"
                )
            booking.booking_status = new_status
            session.add(
                BookingStatusHistory(
                    hotel_booking_id=booking.id,
                    previous_status=previous.value,
                    new_status=new_status.value,
                    reason=reason,
                )
            )
            await session.flush()
        return booking

    async def create_flight_booking(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        trip_id: uuid.UUID | None,
        offer_id: uuid.UUID,
        values: dict,
    ) -> FlightBooking:
        async with _transaction(session):
            existing = await self.flight_bookings.get_by_idempotency_key(
                session, user_id, values["idempotency_key"]
            )
            if existing is not None:
                return existing
            offer = await session.scalar(select(FlightOffer).where(FlightOffer.id == offer_id))
            if offer is None or (offer.expires_at and offer.expires_at <= datetime.now(UTC)):
                raise ValueError(
                    "Flight offer is missing or expired; refresh the price before booking"
                )
            if offer.trip_id is not None:
                owned_trip = await session.scalar(
                    select(Trip.id).where(Trip.id == offer.trip_id, Trip.user_id == user_id)
                )
                if owned_trip is None or trip_id != offer.trip_id:
                    raise OwnedRecordNotFound("Flight offer not found for this user and trip")
            if trip_id is not None and not await session.scalar(
                select(Trip.id).where(Trip.id == trip_id, Trip.user_id == user_id)
            ):
                raise OwnedRecordNotFound("Trip not found")
            if offer.trip_id != trip_id:
                raise ValueError("Booking trip must match the selected flight offer")
            booking = await self.flight_bookings.create_for_user(
                session,
                user_id=user_id,
                values={**values, "trip_id": trip_id, "offer_id": offer_id},
            )
        return booking

    async def create_hotel_booking(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        trip_id: uuid.UUID | None,
        offer_id: uuid.UUID,
        values: dict,
    ) -> HotelBooking:
        async with session.begin():
            existing = await self.hotel_bookings.get_by_idempotency_key(
                session, user_id, values["idempotency_key"]
            )
            if existing is not None:
                return existing
            offer = await session.scalar(select(HotelOffer).where(HotelOffer.id == offer_id))
            if offer is None or (offer.expires_at and offer.expires_at <= datetime.now(UTC)):
                raise ValueError(
                    "Hotel offer is missing or expired; refresh the price before booking"
                )
            if offer.trip_id is not None:
                owned_trip = await session.scalar(
                    select(Trip.id).where(Trip.id == offer.trip_id, Trip.user_id == user_id)
                )
                if owned_trip is None or trip_id != offer.trip_id:
                    raise OwnedRecordNotFound("Hotel offer not found for this user and trip")
            if trip_id is not None and not await session.scalar(
                select(Trip.id).where(Trip.id == trip_id, Trip.user_id == user_id)
            ):
                raise OwnedRecordNotFound("Trip not found")
            if offer.trip_id != trip_id:
                raise ValueError("Booking trip must match the selected hotel offer")
            booking = await self.hotel_bookings.create_for_user(
                session,
                user_id=user_id,
                values={**values, "trip_id": trip_id, "offer_id": offer_id},
            )
        return booking
