"""Validated request and response contracts for itinerary planning."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pycountry import currencies
from pydantic import AwareDatetime, Field, field_validator, model_validator

from app.db.models import TripStatus
from app.schemas.travel import Schema


def _currency(value: str) -> str:
    normalized = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", normalized) or currencies.get(alpha_3=normalized) is None:
        raise ValueError("Currency must be a supported ISO 4217 code")
    return normalized


class SelectedActivity(Schema):
    activity_id: str | None = Field(default=None, min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    location: str | None = Field(default=None, max_length=300)
    preferred_date: date | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    preferred_start_time: time | None = None
    duration_minutes: int = Field(default=60, ge=15, le=720)
    duration_is_estimate: bool = True
    estimated_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str | None = None
    category: str = Field(default="user_selected", min_length=1, max_length=80)
    booking_requirement: Literal["none", "optional", "required"] = "none"
    source_url: str | None = Field(default=None, max_length=2000)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str | None) -> str | None:
        return _currency(value) if value is not None else None

    @model_validator(mode="after")
    def validate_price(self) -> SelectedActivity:
        if self.estimated_cost is not None and self.currency is None:
            raise ValueError("A currency is required when an activity cost is provided")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Activity coordinates require both latitude and longitude")
        return self


class ItineraryPlanRequest(Schema):
    origin: str = Field(min_length=2, max_length=160)
    destination: str = Field(min_length=2, max_length=160)
    departure_date: date
    return_date: date
    adults: int = Field(default=1, ge=1, le=9)
    child_ages: list[int] = Field(default_factory=list, max_length=8)
    room_count: int = Field(default=1, ge=1, le=9)
    budget_amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    budget_currency: str = "USD"
    interests: list[str] = Field(default_factory=list, max_length=30)
    travel_style: str | None = Field(default=None, max_length=80)
    accommodation_preferences: list[str] = Field(default_factory=list, max_length=30)
    transportation_preferences: list[str] = Field(default_factory=list, max_length=30)
    dietary_preferences: list[str] = Field(default_factory=list, max_length=30)
    accessibility_requirements: list[str] = Field(default_factory=list, max_length=30)
    guest_nationality: str | None = Field(default=None, min_length=2, max_length=2)
    origin_airport_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    destination_airport_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    existing_flight_booking_id: uuid.UUID | None = None
    existing_hotel_booking_id: uuid.UUID | None = None
    search_flights: bool = False
    search_hotels: bool = False
    timezone_name: str | None = Field(default=None, max_length=100)
    selected_activities: list[SelectedActivity] = Field(default_factory=list, max_length=60)
    additional_instructions: str | None = Field(default=None, max_length=4000)

    @field_validator("origin", "destination")
    @classmethod
    def normalize_location(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 2:
            raise ValueError("Origin and destination must contain at least two characters")
        return normalized

    @field_validator("budget_currency")
    @classmethod
    def validate_budget_currency(cls, value: str) -> str:
        return _currency(value)

    @field_validator("guest_nationality", mode="before")
    @classmethod
    def normalize_nationality(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None

    @field_validator("guest_nationality")
    @classmethod
    def validate_nationality(cls, value: str | None) -> str | None:
        if value is not None and (len(value) != 2 or not value.isalpha()):
            raise ValueError("Guest nationality must be a two-letter country code")
        return value

    @field_validator("timezone_name")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except ZoneInfoNotFoundError as exc:
                raise ValueError("Timezone must be a recognized IANA timezone") from exc
        return value

    @field_validator(
        "interests",
        "accommodation_preferences",
        "transportation_preferences",
        "dietary_preferences",
        "accessibility_requirements",
    )
    @classmethod
    def normalize_preferences(cls, values: list[str]) -> list[str]:
        normalized = [item.strip() for item in values]
        if any(not item for item in normalized):
            raise ValueError("Preference values must not be blank")
        return normalized

    @field_validator("child_ages")
    @classmethod
    def validate_child_ages(cls, values: list[int]) -> list[int]:
        if any(age < 0 or age > 17 for age in values):
            raise ValueError("Child ages must be between 0 and 17")
        return values

    @model_validator(mode="after")
    def validate_trip(self) -> ItineraryPlanRequest:
        if self.departure_date < datetime.now(UTC).date():
            raise ValueError("Departure date must not be in the past")
        if self.return_date <= self.departure_date:
            raise ValueError("Return date must be after departure date")
        if self.day_count > 30:
            raise ValueError("An itinerary may cover at most 30 calendar days")
        if self.adults + len(self.child_ages) > 9:
            raise ValueError("Total travelers must not exceed 9")
        if self.search_flights and not (self.origin_airport_code and self.destination_airport_code):
            raise ValueError("Flight search requires origin and destination IATA airport codes")
        if self.search_hotels and self.guest_nationality is None:
            raise ValueError("Hotel search requires a two-letter guest nationality")
        if self.existing_flight_booking_id and self.search_flights:
            raise ValueError("Do not search flights when an existing flight booking is supplied")
        if self.existing_hotel_booking_id and self.search_hotels:
            raise ValueError("Do not search hotels when an existing hotel booking is supplied")
        if self.search_hotels and len(self.child_ages) > 17 * self.adults:
            raise ValueError("Hotel search requires supported adult and child occupancy")
        return self

    @property
    def traveler_count(self) -> int:
        return self.adults + len(self.child_ages)

    @property
    def day_count(self) -> int:
        return (self.return_date - self.departure_date).days + 1


class Activity(Schema):
    activity_id: str
    name: str
    description: str | None = None
    location: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    start_at: AwareDatetime
    end_at: AwareDatetime
    duration_minutes: int = Field(ge=1)
    duration_is_estimate: bool = False
    estimated_cost: Decimal | None = Field(default=None, ge=0)
    currency: str | None = None
    category: str
    source: str
    source_url: str | None = None
    booking_requirement: Literal["none", "optional", "required"] = "none"
    verification_status: Literal["unverified", "provider_listed", "user_selected", "confirmed"]
    user_approved: bool = False
    confirmed_booking_id: uuid.UUID | None = None
    timezone_name: str | None = None
    timezone_verified: bool = False
    time_basis: Literal["provider_timezone", "user_timezone", "utc_estimate"]

    @model_validator(mode="after")
    def validate_schedule(self) -> Activity:
        if self.end_at <= self.start_at:
            raise ValueError("Activity end time must be after its start time")
        if self.start_at.utcoffset() is None or self.end_at.utcoffset() is None:
            raise ValueError("Activity datetimes must be timezone-aware")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Activity coordinates require both latitude and longitude")
        if self.estimated_cost is not None and self.currency is None:
            raise ValueError("Activity cost must include its currency")
        return self


class ItineraryDay(Schema):
    day_number: int = Field(ge=1)
    date: date
    title: str
    description: str | None = None
    activities: list[Activity] = Field(default_factory=list, max_length=20)
    estimated_cost: Decimal | None = None
    considerations: list[str] = Field(default_factory=list)


class BudgetSummary(Schema):
    currency: str
    categories: dict[str, Decimal | None]
    estimated_total: Decimal
    per_person_estimate: Decimal | None
    daily_totals: dict[str, Decimal]
    user_budget: Decimal | None
    remaining_budget: Decimal | None
    over_budget: bool | None
    complete: bool
    missing_categories: list[str]
    warnings: list[str]


class ItineraryPlanResponse(Schema):
    trip_id: uuid.UUID
    status: TripStatus
    version: int
    origin: str
    destination: str
    departure_date: date
    return_date: date
    traveler_count: int
    itinerary: list[ItineraryDay]
    budget: BudgetSummary
    overview: str
    recommendations: list[str]
    warnings: list[str]
    source_metadata: dict[str, Any]


class ActivityChange(Schema):
    action: Literal["add", "remove", "replace"]
    day_number: int = Field(ge=1)
    activity_id: str | None = Field(default=None, min_length=1, max_length=160)
    activity: SelectedActivity | None = None

    @model_validator(mode="after")
    def validate_action(self) -> ActivityChange:
        if self.action == "add" and self.activity is None:
            raise ValueError("Adding an activity requires activity data")
        if self.action in {"remove", "replace"} and self.activity_id is None:
            raise ValueError("Removing or replacing requires an activity_id")
        if self.action == "replace" and self.activity is None:
            raise ValueError("Replacing an activity requires replacement activity data")
        return self


class ItineraryPatchRequest(Schema):
    changes: list[ActivityChange] = Field(default_factory=list, max_length=100)
    budget_amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    budget_currency: str | None = None
    departure_date: date | None = None
    return_date: date | None = None

    @field_validator("budget_currency")
    @classmethod
    def validate_currency(cls, value: str | None) -> str | None:
        return _currency(value) if value is not None else None

    @model_validator(mode="after")
    def validate_dates(self) -> ItineraryPatchRequest:
        if self.budget_currency and self.budget_amount is None:
            raise ValueError("budget_amount is required when changing budget_currency")
        if (
            not self.changes
            and self.budget_amount is None
            and self.departure_date is None
            and self.return_date is None
        ):
            raise ValueError("At least one itinerary or budget change is required")
        return self


class ItineraryRegenerateRequest(Schema):
    trip_id: uuid.UUID
    planning_request: ItineraryPlanRequest | None = None


class ItineraryDayRegenerateRequest(Schema):
    trip_id: uuid.UUID
    planning_request: ItineraryPlanRequest | None = None
