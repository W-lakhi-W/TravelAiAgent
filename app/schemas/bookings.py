"""Authenticated booking request and response contracts."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.models import PassengerType


class PassengerProfileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date
    passenger_type: PassengerType = PassengerType.ADULT
    title: Literal["mr", "mrs", "ms", "miss", "dr"]
    gender: Literal["m", "f"]
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone_number: str = Field(min_length=5, max_length=40)
    passport_country: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")

    @field_validator("first_name", "last_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(character) < 32 for character in value):
            raise ValueError("Passenger names must be valid text")
        return value


class PassengerProfileRead(PassengerProfileCreate):
    id: UUID
    user_id: UUID | None
    flight_booking_id: UUID | None
    created_at: datetime


class HotelGuestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occupancy_number: int = Field(ge=1, le=20)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    phone: str | None = Field(default=None, min_length=5, max_length=40)


class FlightBookingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offer_id: UUID
    verification_id: UUID
    verified_price: Decimal = Field(ge=0, max_digits=14, decimal_places=4)
    currency: str = Field(pattern=r"^[A-Za-z]{3}$")
    passenger_ids: list[UUID] = Field(min_length=1, max_length=9)


class HotelBookingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offer_id: UUID
    verification_id: UUID
    verified_price: Decimal = Field(ge=0, max_digits=14, decimal_places=4)
    currency: str = Field(pattern=r"^[A-Za-z]{3}$")
    guests: list[HotelGuestInput] = Field(min_length=1, max_length=20)
    confirm_booking: Literal[True]


class CancellationConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote_id: str | None = Field(default=None, min_length=1, max_length=240)
    refund_amount: Decimal | None = Field(default=None, ge=0)
    refund_currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    policy_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class BookingRead(BaseModel):
    booking_id: UUID
    booking_type: Literal["flight", "hotel"]
    provider: str
    provider_booking_id: str | None
    booking_reference: str | None
    booking_status: str
    workflow_status: str
    payment_status: str
    cancellation_status: str
    reconciliation_required: bool
    amount: Decimal
    currency: str
    verification_id: UUID | None
    created_at: datetime
    updated_at: datetime
    failure_reason: str | None = None
    provider_details: dict[str, Any] = Field(default_factory=dict)
