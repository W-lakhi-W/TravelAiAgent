"""Pydantic request and response contracts for persisted travel data."""

from __future__ import annotations

import re
import uuid
from datetime import date as DateType
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from app.db.models import (
    ConversationStatus,
    FlightBookingStatus,
    GuestType,
    HotelBookingStatus,
    PassengerType,
    PaymentStatus,
    TripStatus,
)
from app.services.security import validate_password_strength


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")


def _normalize_currency(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", value):
        raise ValueError("Currency must be a three-letter ISO 4217 code")
    return value


def _normalize_email(value: str) -> str:
    value = value.strip().casefold()
    if len(value) > 320 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise ValueError("A valid email address is required")
    return value


def _require_aware_datetime(value: datetime | None) -> datetime | None:
    if value is not None and value.utcoffset() is None:
        raise ValueError("Datetime must include a timezone")
    return value


class UserCreate(Schema):
    email: str
    password: SecretStr = Field(min_length=12, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value)

    @field_validator("full_name")
    @classmethod
    def trim_full_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Full name is required")
        return normalized

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        validate_password_strength(value.get_secret_value())
        return value


class UserUpdate(Schema):
    email: str | None = None
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    is_active: bool | None = None
    is_verified: bool | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str | None) -> str | None:
        return _normalize_email(value) if value is not None else None


class UserRead(Schema):
    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    is_verified: bool
    created_at: datetime
    updated_at: datetime


class TravelPreferenceCreate(Schema):
    preferred_currency: str | None = Field(default=None, min_length=3, max_length=3)
    preferred_cabin_class: str | None = Field(default=None, max_length=32)
    preferred_hotel_rating: int | None = Field(default=None, ge=1, le=5)
    preferred_travel_style: str | None = Field(default=None, max_length=80)
    dietary_preferences: list[str] = Field(default_factory=list, max_length=30)
    accessibility_requirements: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("preferred_currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return _normalize_currency(value) if value is not None else None


class TravelPreferenceUpdate(TravelPreferenceCreate):
    pass


class TravelPreferenceRead(Schema):
    id: uuid.UUID
    user_id: uuid.UUID
    preferred_currency: str | None
    preferred_cabin_class: str | None
    preferred_hotel_rating: int | None
    preferred_travel_style: str | None
    dietary_preferences: list[str]
    accessibility_requirements: list[str]
    created_at: datetime
    updated_at: datetime


class ConversationCreate(Schema):
    title: str | None = Field(default=None, max_length=200)


class ConversationUpdate(Schema):
    title: str | None = Field(default=None, max_length=200)
    status: ConversationStatus | None = None


class ConversationRead(Schema):
    id: uuid.UUID
    user_id: uuid.UUID
    title: str | None
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime


class MessageCreate(Schema):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1, max_length=100_000)
    provider_metadata: dict[str, Any] = Field(default_factory=dict)


class MessageRead(Schema):
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    created_at: datetime


class TripCreate(Schema):
    name: str = Field(min_length=1, max_length=160)
    origin: str = Field(min_length=1, max_length=160)
    destination: str = Field(min_length=1, max_length=160)
    departure_date: DateType
    return_date: DateType | None = None
    travelers_count: int = Field(default=1, ge=1, le=100)
    currency: str = "USD"
    estimated_budget: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    status: TripStatus = TripStatus.DRAFT

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return _normalize_currency(value)

    @model_validator(mode="after")
    def validate_dates(self) -> TripCreate:
        if self.return_date is not None and self.return_date < self.departure_date:
            raise ValueError("Return date cannot be before departure date")
        return self


class TripUpdate(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    origin: str | None = Field(default=None, min_length=1, max_length=160)
    destination: str | None = Field(default=None, min_length=1, max_length=160)
    departure_date: DateType | None = None
    return_date: DateType | None = None
    travelers_count: int | None = Field(default=None, ge=1, le=100)
    currency: str | None = None
    estimated_budget: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    status: TripStatus | None = None

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str | None) -> str | None:
        return _normalize_currency(value) if value is not None else None

    @model_validator(mode="after")
    def validate_dates(self) -> TripUpdate:
        if self.departure_date and self.return_date and self.return_date < self.departure_date:
            raise ValueError("Return date cannot be before departure date")
        return self


class TripRead(Schema):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    origin: str
    destination: str
    departure_date: DateType
    return_date: DateType | None
    travelers_count: int
    currency: str
    estimated_budget: Decimal | None
    status: TripStatus
    created_at: datetime
    updated_at: datetime


class ItineraryCreate(Schema):
    day_number: int = Field(ge=1)
    date: DateType
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    activities: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    estimated_cost: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)


class ItineraryUpdate(Schema):
    day_number: int | None = Field(default=None, ge=1)
    date: DateType | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10_000)
    activities: list[dict[str, Any]] | None = Field(default=None, max_length=100)
    estimated_cost: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)


class ItineraryRead(Schema):
    id: uuid.UUID
    trip_id: uuid.UUID
    day_number: int
    date: DateType
    title: str
    description: str | None
    activities: list[dict[str, Any]]
    estimated_cost: Decimal | None
    created_at: datetime
    updated_at: datetime


class FlightOfferCreate(Schema):
    trip_id: uuid.UUID | None = None
    provider: str = Field(min_length=1, max_length=80)
    provider_offer_id: str = Field(min_length=1, max_length=240)
    origin: str = Field(min_length=1, max_length=160)
    destination: str = Field(min_length=1, max_length=160)
    departure_datetime: datetime
    arrival_datetime: datetime
    airline: str | None = Field(default=None, max_length=160)
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str
    expires_at: datetime | None = None
    provider_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return _normalize_currency(value)

    @field_validator("departure_datetime", "arrival_datetime", "expires_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        return _require_aware_datetime(value)

    @model_validator(mode="after")
    def validate_schedule(self) -> FlightOfferCreate:
        if self.arrival_datetime <= self.departure_datetime:
            raise ValueError("Arrival must be after departure")
        return self


class FlightOfferRead(Schema):
    id: uuid.UUID
    trip_id: uuid.UUID | None
    provider: str
    provider_offer_id: str
    origin: str
    destination: str
    departure_datetime: datetime
    arrival_datetime: datetime
    airline: str | None
    price: Decimal
    currency: str
    expires_at: datetime | None
    created_at: datetime


class HotelOfferCreate(Schema):
    trip_id: uuid.UUID | None = None
    provider: str = Field(min_length=1, max_length=80)
    provider_offer_id: str = Field(min_length=1, max_length=240)
    hotel_name: str = Field(min_length=1, max_length=240)
    destination: str = Field(min_length=1, max_length=160)
    check_in: DateType
    check_out: DateType
    room_count: int = Field(default=1, ge=1, le=100)
    guest_count: int = Field(default=1, ge=1, le=500)
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str
    expires_at: datetime | None = None
    provider_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return _normalize_currency(value)

    @field_validator("expires_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        return _require_aware_datetime(value)

    @model_validator(mode="after")
    def validate_dates(self) -> HotelOfferCreate:
        if self.check_out <= self.check_in:
            raise ValueError("Check-out date must be after check-in date")
        return self


class HotelOfferRead(Schema):
    id: uuid.UUID
    trip_id: uuid.UUID | None
    provider: str
    provider_offer_id: str
    hotel_name: str
    destination: str
    check_in: DateType
    check_out: DateType
    room_count: int
    guest_count: int
    price: Decimal
    currency: str
    expires_at: datetime | None
    created_at: datetime


class FlightBookingCreate(Schema):
    trip_id: uuid.UUID | None = None
    provider: str = Field(min_length=1, max_length=80)
    offer_id: uuid.UUID
    total_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str
    idempotency_key: str = Field(min_length=8, max_length=160)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return _normalize_currency(value)


class FlightBookingRead(Schema):
    id: uuid.UUID
    user_id: uuid.UUID
    trip_id: uuid.UUID | None
    provider: str
    provider_booking_id: str | None
    offer_id: uuid.UUID
    booking_reference: str | None
    booking_status: FlightBookingStatus
    total_amount: Decimal
    currency: str
    payment_status: PaymentStatus
    created_at: datetime
    updated_at: datetime


class HotelBookingCreate(Schema):
    trip_id: uuid.UUID | None = None
    provider: str = Field(min_length=1, max_length=80)
    offer_id: uuid.UUID
    total_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str
    idempotency_key: str = Field(min_length=8, max_length=160)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return _normalize_currency(value)


class HotelBookingRead(Schema):
    id: uuid.UUID
    user_id: uuid.UUID
    trip_id: uuid.UUID | None
    provider: str
    provider_booking_id: str | None
    offer_id: uuid.UUID
    booking_reference: str | None
    booking_status: HotelBookingStatus
    total_amount: Decimal
    currency: str
    payment_status: PaymentStatus
    created_at: datetime
    updated_at: datetime


class PassengerCreate(Schema):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: DateType | None = None
    passenger_type: PassengerType = PassengerType.ADULT
    passport_country: str | None = Field(default=None, min_length=2, max_length=2)

    @field_validator("passport_country")
    @classmethod
    def normalize_passport_country(cls, value: str | None) -> str | None:
        return value.upper() if value is not None else None


class PassengerRead(Schema):
    id: uuid.UUID
    flight_booking_id: uuid.UUID
    first_name: str
    last_name: str
    date_of_birth: DateType | None
    passenger_type: PassengerType
    passport_country: str | None
    created_at: datetime


class HotelGuestCreate(Schema):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    guest_type: GuestType = GuestType.ADULT


class HotelGuestRead(Schema):
    id: uuid.UUID
    hotel_booking_id: uuid.UUID
    first_name: str
    last_name: str
    guest_type: GuestType
    created_at: datetime


class PaymentCreate(Schema):
    flight_booking_id: uuid.UUID | None = None
    hotel_booking_id: uuid.UUID | None = None
    provider: str = Field(min_length=1, max_length=80)
    provider_payment_id: str | None = Field(default=None, max_length=240)
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    currency: str
    payment_status: PaymentStatus = PaymentStatus.PENDING

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return _normalize_currency(value)

    @model_validator(mode="after")
    def require_exactly_one_booking(self) -> PaymentCreate:
        if (self.flight_booking_id is None) == (self.hotel_booking_id is None):
            raise ValueError("Payment must reference exactly one booking")
        return self


class PaymentRead(Schema):
    id: uuid.UUID
    user_id: uuid.UUID
    flight_booking_id: uuid.UUID | None
    hotel_booking_id: uuid.UUID | None
    provider: str
    provider_payment_id: str | None
    amount: Decimal
    currency: str
    payment_status: PaymentStatus
    created_at: datetime
    updated_at: datetime


class BookingStatusTransition(Schema):
    new_status: FlightBookingStatus | HotelBookingStatus
    reason: str | None = Field(default=None, max_length=500)


class BookingStatusHistoryRead(Schema):
    id: uuid.UUID
    flight_booking_id: uuid.UUID | None
    hotel_booking_id: uuid.UUID | None
    previous_status: str | None
    new_status: str
    reason: str | None
    created_at: datetime


Item = TypeVar("Item")


class Page[Item](Schema):
    items: list[Item]
    total: int = Field(ge=0)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
