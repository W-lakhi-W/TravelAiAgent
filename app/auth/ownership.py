"""Reusable 404-on-mismatch checks for user-owned travel resources."""

import uuid
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Conversation,
    FlightBooking,
    HotelBooking,
    HotelGuest,
    Itinerary,
    Message,
    Passenger,
    Payment,
    TravelPreference,
    Trip,
)

_OwnedModel = type[Any]
_query_for: dict[_OwnedModel, Callable[[uuid.UUID, uuid.UUID], Select[Any]]] = {
    TravelPreference: lambda resource_id, user_id: select(TravelPreference).where(
        TravelPreference.id == resource_id, TravelPreference.user_id == user_id
    ),
    Conversation: lambda resource_id, user_id: select(Conversation).where(
        Conversation.id == resource_id, Conversation.user_id == user_id
    ),
    Message: lambda resource_id, user_id: (
        select(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Message.id == resource_id, Conversation.user_id == user_id)
    ),
    Trip: lambda resource_id, user_id: select(Trip).where(
        Trip.id == resource_id, Trip.user_id == user_id
    ),
    Itinerary: lambda resource_id, user_id: (
        select(Itinerary)
        .join(Trip, Itinerary.trip_id == Trip.id)
        .where(Itinerary.id == resource_id, Trip.user_id == user_id)
    ),
    FlightBooking: lambda resource_id, user_id: select(FlightBooking).where(
        FlightBooking.id == resource_id, FlightBooking.user_id == user_id
    ),
    HotelBooking: lambda resource_id, user_id: select(HotelBooking).where(
        HotelBooking.id == resource_id, HotelBooking.user_id == user_id
    ),
    Passenger: lambda resource_id, user_id: (
        select(Passenger)
        .join(FlightBooking, Passenger.flight_booking_id == FlightBooking.id)
        .where(Passenger.id == resource_id, FlightBooking.user_id == user_id)
    ),
    HotelGuest: lambda resource_id, user_id: (
        select(HotelGuest)
        .join(HotelBooking, HotelGuest.hotel_booking_id == HotelBooking.id)
        .where(HotelGuest.id == resource_id, HotelBooking.user_id == user_id)
    ),
    Payment: lambda resource_id, user_id: select(Payment).where(
        Payment.id == resource_id, Payment.user_id == user_id
    ),
}


async def require_owned_resource(
    session: AsyncSession,
    *,
    model: _OwnedModel,
    resource_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Any:
    """Return a record only when owned by user_id; hide other users' existence."""
    query_builder = _query_for.get(model)
    if query_builder is None:
        raise TypeError("Unsupported owned resource type")
    record = await session.scalar(query_builder(resource_id, user_id))
    if record is None:
        raise HTTPException(status_code=404, detail="Resource not found")
    return record
