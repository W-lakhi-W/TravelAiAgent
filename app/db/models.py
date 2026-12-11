"""Travel domain ORM models and database-level integrity constraints."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy import (
    Enum as SqlEnum,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base


class ConversationStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    CLOSED = "closed"


class TripStatus(StrEnum):
    DRAFT = "draft"
    PLANNED = "planned"
    BOOKED = "booked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class FlightBookingStatus(StrEnum):
    PENDING = "pending"
    PRICE_VERIFICATION = "price_verification"
    PAYMENT_PENDING = "payment_pending"
    BOOKING_IN_PROGRESS = "booking_in_progress"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    CANCELLATION_PENDING = "cancellation_pending"
    CANCELLED = "cancelled"
    MODIFICATION_PENDING = "modification_pending"


class HotelBookingStatus(StrEnum):
    PENDING = "pending"
    PRICE_VERIFICATION = "price_verification"
    PAYMENT_PENDING = "payment_pending"
    BOOKING_IN_PROGRESS = "booking_in_progress"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    CANCELLATION_PENDING = "cancellation_pending"
    CANCELLED = "cancelled"
    MODIFICATION_PENDING = "modification_pending"


class PaymentStatus(StrEnum):
    PENDING = "pending"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    FAILED = "failed"
    REFUNDED = "refunded"
    PARTIALLY_REFUNDED = "partially_refunded"


class PassengerType(StrEnum):
    ADULT = "adult"
    CHILD = "child"
    INFANT = "infant"


class GuestType(StrEnum):
    ADULT = "adult"
    CHILD = "child"


def _enum(enum_class: type[StrEnum], name: str) -> SqlEnum:
    return SqlEnum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda values: [value.value for value in values],
    )


def _clean_metadata(value: dict[str, Any] | None) -> dict[str, Any]:
    """Drop common credentials and personal-data fields from flexible metadata."""
    blocked = {
        "authorization",
        "access_token",
        "refresh_token",
        "password",
        "hashed_password",
        "passport",
        "passport_number",
        "card_number",
        "cvv",
        "cvc",
        "date_of_birth",
        "dob",
        "email",
        "phone",
        "first_name",
        "last_name",
    }

    def clean(item: Any) -> Any:
        if isinstance(item, dict):
            return {
                str(key): clean(child)
                for key, child in item.items()
                if str(key).casefold() not in blocked
            }
        if isinstance(item, list):
            return [clean(child) for child in item]
        return item

    return clean(value or {})


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint("email = lower(trim(email))", name="ck_users_email_normalized"),
        Index("ix_users_email", "email"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(256), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=text("true")
    )
    is_verified: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )

    travel_preference: Mapped[TravelPreference | None] = relationship(
        back_populates="user", uselist=False, lazy="raise"
    )
    conversations: Mapped[list[Conversation]] = relationship(back_populates="user", lazy="raise")
    trips: Mapped[list[Trip]] = relationship(back_populates="user", lazy="raise")
    flight_bookings: Mapped[list[FlightBooking]] = relationship(back_populates="user", lazy="raise")
    hotel_bookings: Mapped[list[HotelBooking]] = relationship(back_populates="user", lazy="raise")
    payments: Mapped[list[Payment]] = relationship(back_populates="user", lazy="raise")
    refresh_tokens: Mapped[list[RefreshToken]] = relationship(back_populates="user", lazy="raise")

    @validates("email")
    def normalize_email(self, _key: str, value: str) -> str:
        normalized = value.strip().casefold()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized):
            raise ValueError("A valid email address is required")
        return normalized


class TravelPreference(TimestampMixin, Base):
    __tablename__ = "travel_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_travel_preferences_user_id"),
        CheckConstraint(
            "preferred_currency IS NULL OR "
            "(length(preferred_currency) = 3 AND preferred_currency = upper(preferred_currency))",
            name="ck_travel_preferences_currency",
        ),
        CheckConstraint(
            "preferred_hotel_rating IS NULL OR preferred_hotel_rating BETWEEN 1 AND 5",
            name="ck_travel_preferences_hotel_rating",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    preferred_currency: Mapped[str | None] = mapped_column(String(3))
    preferred_cabin_class: Mapped[str | None] = mapped_column(String(32))
    preferred_hotel_rating: Mapped[int | None] = mapped_column(Integer)
    preferred_travel_style: Mapped[str | None] = mapped_column(String(80))
    dietary_preferences: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    accessibility_requirements: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    user: Mapped[User] = relationship(back_populates="travel_preference", lazy="raise")


class Conversation(TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_user_updated", "user_id", "updated_at"),
        UniqueConstraint("user_id", "id", name="uq_conversations_user_id_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[ConversationStatus] = mapped_column(
        _enum(ConversationStatus, "conversation_status"),
        nullable=False,
        default=ConversationStatus.ACTIVE,
        server_default=ConversationStatus.ACTIVE.value,
    )

    user: Mapped[User] = relationship(back_populates="conversations", lazy="raise")
    messages: Mapped[list[Message]] = relationship(back_populates="conversation", lazy="raise")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('system', 'user', 'assistant', 'tool')", name="ck_messages_role"),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="RESTRICT"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages", lazy="raise")

    @validates("provider_metadata")
    def sanitize_metadata(self, _key: str, value: dict[str, Any] | None) -> dict[str, Any]:
        return _clean_metadata(value)


class ConversationSummary(TimestampMixin, Base):
    __tablename__ = "conversation_summaries"
    __table_args__ = (
        UniqueConstraint("conversation_id", name="uq_conversation_summaries_conversation"),
        CheckConstraint("version > 0", name="ck_conversation_summaries_version"),
        ForeignKeyConstraint(
            ["user_id", "conversation_id"],
            ["conversations.user_id", "conversations.id"],
            ondelete="CASCADE",
            name="fk_conversation_summaries_owner_conversation",
        ),
        Index("ix_conversation_summaries_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    summarized_message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class MemoryCandidate(TimestampMixin, Base):
    __tablename__ = "memory_candidates"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'revoked')",
            name="ck_memory_candidates_status",
        ),
        CheckConstraint("length(trim(memory_key)) > 0", name="ck_memory_candidates_key"),
        Index(
            "uq_memory_candidates_pending_key",
            "user_id",
            "memory_key",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        UniqueConstraint("user_id", "id", name="uq_memory_candidates_user_id_id"),
        ForeignKeyConstraint(
            ["user_id", "conversation_id"],
            ["conversations.user_id", "conversations.id"],
            ondelete="CASCADE",
            name="fk_memory_candidates_owner_conversation",
        ),
        Index("ix_memory_candidates_user_status", "user_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    memory_type: Mapped[str] = mapped_column(String(40), nullable=False)
    memory_key: Mapped[str] = mapped_column(String(80), nullable=False)
    proposed_value: Mapped[str] = mapped_column(String(1000), nullable=False)
    evidence: Mapped[str] = mapped_column(String(1500), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserMemory(TimestampMixin, Base):
    __tablename__ = "user_memories"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'revoked')", name="ck_user_memories_status"),
        CheckConstraint("length(trim(memory_key)) > 0", name="ck_user_memories_key"),
        Index(
            "uq_user_memories_active_key",
            "user_id",
            "memory_key",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_user_memories_user_expiry", "user_id", "expires_at"),
        ForeignKeyConstraint(
            ["user_id", "source_candidate_id"],
            ["memory_candidates.user_id", "memory_candidates.id"],
            ondelete="CASCADE",
            name="fk_user_memories_owner_candidate",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    memory_type: Mapped[str] = mapped_column(String(40), nullable=False)
    memory_key: Mapped[str] = mapped_column(String(80), nullable=False)
    memory_value: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversations.id", ondelete="SET NULL")
    )
    source_candidate_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), unique=True)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="active",
        server_default="active",
    )
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MemorySettings(Base):
    __tablename__ = "memory_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    long_term_memory_enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    conversation_summarization_enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    memory_extraction_enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Trip(TimestampMixin, Base):
    __tablename__ = "trips"
    __table_args__ = (
        UniqueConstraint("user_id", "id", name="uq_trips_user_id"),
        CheckConstraint(
            "return_date IS NULL OR return_date >= departure_date", name="ck_trips_dates"
        ),
        CheckConstraint("travelers_count > 0", name="ck_trips_travelers_positive"),
        CheckConstraint(
            "length(currency) = 3 AND currency = upper(currency)", name="ck_trips_currency"
        ),
        CheckConstraint(
            "estimated_budget IS NULL OR estimated_budget >= 0", name="ck_trips_budget"
        ),
        Index("ix_trips_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    origin: Mapped[str] = mapped_column(String(160), nullable=False)
    destination: Mapped[str] = mapped_column(String(160), nullable=False)
    departure_date: Mapped[date] = mapped_column(Date, nullable=False)
    return_date: Mapped[date | None] = mapped_column(Date)
    travelers_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="USD", server_default="USD"
    )
    estimated_budget: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    planning_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    budget_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    source_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[TripStatus] = mapped_column(
        _enum(TripStatus, "trip_status"),
        nullable=False,
        default=TripStatus.DRAFT,
        server_default="draft",
    )

    user: Mapped[User] = relationship(back_populates="trips", lazy="raise")
    itineraries: Mapped[list[Itinerary]] = relationship(back_populates="trip", lazy="raise")
    flight_offers: Mapped[list[FlightOffer]] = relationship(back_populates="trip", lazy="raise")
    hotel_offers: Mapped[list[HotelOffer]] = relationship(back_populates="trip", lazy="raise")
    flight_bookings: Mapped[list[FlightBooking]] = relationship(
        back_populates="trip", lazy="raise", viewonly=True
    )
    hotel_bookings: Mapped[list[HotelBooking]] = relationship(
        back_populates="trip", lazy="raise", viewonly=True
    )


class Itinerary(TimestampMixin, Base):
    __tablename__ = "itineraries"
    __table_args__ = (
        UniqueConstraint(
            "trip_id", "day_number", "version", name="uq_itineraries_trip_day_version"
        ),
        CheckConstraint("day_number > 0", name="ck_itineraries_day_positive"),
        CheckConstraint(
            "estimated_cost IS NULL OR estimated_cost >= 0", name="ck_itineraries_cost"
        ),
        Index("ix_itineraries_trip_date", "trip_id", "date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    trip_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("trips.id", ondelete="RESTRICT"), nullable=False
    )
    day_number: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    date: Mapped[date] = mapped_column(Date, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    activities: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    considerations: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    trip: Mapped[Trip] = relationship(back_populates="itineraries", lazy="raise")


class FlightOffer(Base):
    __tablename__ = "flight_offers"
    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_flight_offers_price"),
        CheckConstraint("arrival_datetime > departure_datetime", name="ck_flight_offers_dates"),
        CheckConstraint(
            "length(currency) = 3 AND currency = upper(currency)", name="ck_flight_offers_currency"
        ),
        Index("ix_flight_offers_provider_ref", "provider", "provider_offer_id"),
        Index("ix_flight_offers_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    trip_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("trips.id", ondelete="RESTRICT")
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_offer_id: Mapped[str] = mapped_column(String(240), nullable=False)
    origin: Mapped[str] = mapped_column(String(160), nullable=False)
    destination: Mapped[str] = mapped_column(String(160), nullable=False)
    departure_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    arrival_datetime: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    airline: Mapped[str | None] = mapped_column(String(160))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    trip: Mapped[Trip | None] = relationship(back_populates="flight_offers", lazy="raise")

    @validates("provider_metadata")
    def sanitize_metadata(self, _key: str, value: dict[str, Any] | None) -> dict[str, Any]:
        return _clean_metadata(value)


class HotelOffer(Base):
    __tablename__ = "hotel_offers"
    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_hotel_offers_price"),
        CheckConstraint(
            "length(currency) = 3 AND currency = upper(currency)", name="ck_hotel_offers_currency"
        ),
        CheckConstraint("check_out > check_in", name="ck_hotel_offers_dates"),
        CheckConstraint("room_count > 0 AND guest_count > 0", name="ck_hotel_offers_capacity"),
        Index("ix_hotel_offers_provider_ref", "provider", "provider_offer_id"),
        Index("ix_hotel_offers_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    trip_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("trips.id", ondelete="RESTRICT")
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_offer_id: Mapped[str] = mapped_column(String(240), nullable=False)
    hotel_name: Mapped[str] = mapped_column(String(240), nullable=False)
    destination: Mapped[str] = mapped_column(String(160), nullable=False)
    check_in: Mapped[date] = mapped_column(Date, nullable=False)
    check_out: Mapped[date] = mapped_column(Date, nullable=False)
    room_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    guest_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    trip: Mapped[Trip | None] = relationship(back_populates="hotel_offers", lazy="raise")

    @validates("provider_metadata")
    def sanitize_metadata(self, _key: str, value: dict[str, Any] | None) -> dict[str, Any]:
        return _clean_metadata(value)


class PriceVerificationStatus(StrEnum):
    VERIFIED = "verified"
    PRICE_CHANGED = "price_changed"
    UNAVAILABLE = "unavailable"
    EXPIRED = "expired"
    FAILED = "failed"


class PriceVerification(TimestampMixin, Base):
    """Auditable supplier offer refresh; approvals never create a booking."""

    __tablename__ = "price_verifications"
    __table_args__ = (
        CheckConstraint(
            "(flight_offer_id IS NOT NULL AND hotel_offer_id IS NULL) OR "
            "(flight_offer_id IS NULL AND hotel_offer_id IS NOT NULL)",
            name="ck_price_verifications_one_offer",
        ),
        CheckConstraint("original_price >= 0", name="ck_price_verifications_original_price"),
        CheckConstraint(
            "verified_price IS NULL OR verified_price >= 0",
            name="ck_price_verifications_verified_price",
        ),
        Index("ix_price_verifications_user_created", "user_id", "created_at"),
        Index("ix_price_verifications_flight_offer", "flight_offer_id", "created_at"),
        Index("ix_price_verifications_hotel_offer", "hotel_offer_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    flight_offer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight_offers.id", ondelete="RESTRICT")
    )
    hotel_offer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("hotel_offers.id", ondelete="RESTRICT")
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    offer_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[PriceVerificationStatus] = mapped_column(
        _enum(PriceVerificationStatus, "price_verification_status"), nullable=False
    )
    original_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    original_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    verified_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    verified_currency: Mapped[str | None] = mapped_column(String(3))
    price_difference: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    percentage_difference: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    original_expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    new_expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    provider_reference: Mapped[str | None] = mapped_column(String(240))
    availability_status: Mapped[str] = mapped_column(String(24), nullable=False)
    conditions_changed: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    warnings: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    provider_details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    failure_reason: Mapped[str | None] = mapped_column(String(240))
    superseded: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    approval_status: Mapped[str] = mapped_column(String(16), nullable=False, default="not_required")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    approved_currency: Mapped[str | None] = mapped_column(String(3))


class FlightBooking(TimestampMixin, Base):
    __tablename__ = "flight_bookings"
    __table_args__ = (
        UniqueConstraint("provider", "provider_booking_id", name="uq_flight_bookings_provider_ref"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_flight_bookings_user_idempotency"),
        UniqueConstraint("user_id", "id", name="uq_flight_bookings_user_id"),
        ForeignKeyConstraint(
            ["user_id", "trip_id"],
            ["trips.user_id", "trips.id"],
            name="fk_flight_bookings_trip_owner",
            ondelete="RESTRICT",
        ),
        CheckConstraint("total_amount >= 0", name="ck_flight_bookings_amount"),
        CheckConstraint(
            "length(currency) = 3 AND currency = upper(currency)",
            name="ck_flight_bookings_currency",
        ),
        Index("ix_flight_bookings_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    trip_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_booking_id: Mapped[str | None] = mapped_column(String(240))
    offer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight_offers.id", ondelete="RESTRICT"), nullable=False
    )
    booking_reference: Mapped[str | None] = mapped_column(String(120))
    booking_status: Mapped[FlightBookingStatus] = mapped_column(
        _enum(FlightBookingStatus, "flight_booking_status"),
        nullable=False,
        default=FlightBookingStatus.PENDING,
        server_default=FlightBookingStatus.PENDING.value,
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    payment_status: Mapped[PaymentStatus] = mapped_column(
        _enum(PaymentStatus, "flight_payment_status"),
        nullable=False,
        default=PaymentStatus.PENDING,
        server_default=PaymentStatus.PENDING.value,
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    verification_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("price_verifications.id", ondelete="RESTRICT")
    )
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    reconciliation_required: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    cancellation_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_requested", server_default="not_requested"
    )
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    failure_reason: Mapped[str | None] = mapped_column(String(240))

    user: Mapped[User] = relationship(back_populates="flight_bookings", lazy="raise")
    trip: Mapped[Trip | None] = relationship(
        back_populates="flight_bookings", lazy="raise", viewonly=True
    )
    offer: Mapped[FlightOffer] = relationship(lazy="raise")
    passengers: Mapped[list[Passenger]] = relationship(
        back_populates="flight_booking", lazy="raise"
    )


class HotelBooking(TimestampMixin, Base):
    __tablename__ = "hotel_bookings"
    __table_args__ = (
        UniqueConstraint("provider", "provider_booking_id", name="uq_hotel_bookings_provider_ref"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_hotel_bookings_user_idempotency"),
        UniqueConstraint("user_id", "id", name="uq_hotel_bookings_user_id"),
        ForeignKeyConstraint(
            ["user_id", "trip_id"],
            ["trips.user_id", "trips.id"],
            name="fk_hotel_bookings_trip_owner",
            ondelete="RESTRICT",
        ),
        CheckConstraint("total_amount >= 0", name="ck_hotel_bookings_amount"),
        CheckConstraint(
            "length(currency) = 3 AND currency = upper(currency)", name="ck_hotel_bookings_currency"
        ),
        Index("ix_hotel_bookings_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    trip_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_booking_id: Mapped[str | None] = mapped_column(String(240))
    offer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("hotel_offers.id", ondelete="RESTRICT"), nullable=False
    )
    booking_reference: Mapped[str | None] = mapped_column(String(120))
    booking_status: Mapped[HotelBookingStatus] = mapped_column(
        _enum(HotelBookingStatus, "hotel_booking_status"),
        nullable=False,
        default=HotelBookingStatus.PENDING,
        server_default=HotelBookingStatus.PENDING.value,
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    payment_status: Mapped[PaymentStatus] = mapped_column(
        _enum(PaymentStatus, "hotel_payment_status"),
        nullable=False,
        default=PaymentStatus.PENDING,
        server_default=PaymentStatus.PENDING.value,
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    verification_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("price_verifications.id", ondelete="RESTRICT")
    )
    request_fingerprint: Mapped[str | None] = mapped_column(String(64))
    reconciliation_required: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    cancellation_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_requested", server_default="not_requested"
    )
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    failure_reason: Mapped[str | None] = mapped_column(String(240))

    user: Mapped[User] = relationship(back_populates="hotel_bookings", lazy="raise")
    trip: Mapped[Trip | None] = relationship(
        back_populates="hotel_bookings", lazy="raise", viewonly=True
    )
    offer: Mapped[HotelOffer] = relationship(lazy="raise")
    guests: Mapped[list[HotelGuest]] = relationship(back_populates="hotel_booking", lazy="raise")


class Passenger(Base):
    __tablename__ = "passengers"
    __table_args__ = (
        Index("ix_passengers_flight_booking", "flight_booking_id"),
        Index("ix_passengers_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    flight_booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight_bookings.id", ondelete="RESTRICT")
    )
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    passenger_type: Mapped[PassengerType] = mapped_column(
        _enum(PassengerType, "passenger_type"),
        nullable=False,
        default=PassengerType.ADULT,
        server_default=PassengerType.ADULT.value,
    )
    passport_country: Mapped[str | None] = mapped_column(String(2))
    title: Mapped[str | None] = mapped_column(String(12))
    gender: Mapped[str | None] = mapped_column(String(1))
    email: Mapped[str | None] = mapped_column(String(320))
    phone_number: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    flight_booking: Mapped[FlightBooking | None] = relationship(
        back_populates="passengers", lazy="raise"
    )


class HotelGuest(Base):
    __tablename__ = "hotel_guests"
    __table_args__ = (Index("ix_hotel_guests_hotel_booking", "hotel_booking_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    hotel_booking_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("hotel_bookings.id", ondelete="RESTRICT"), nullable=False
    )
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    guest_type: Mapped[GuestType] = mapped_column(
        _enum(GuestType, "hotel_guest_type"),
        nullable=False,
        default=GuestType.ADULT,
        server_default=GuestType.ADULT.value,
    )
    email: Mapped[str | None] = mapped_column(String(320))
    phone_number: Mapped[str | None] = mapped_column(String(40))
    occupancy_number: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    hotel_booking: Mapped[HotelBooking] = relationship(back_populates="guests", lazy="raise")


class Payment(TimestampMixin, Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(
            "(flight_booking_id IS NULL) <> (hotel_booking_id IS NULL)",
            name="ck_payments_exactly_one_booking",
        ),
        CheckConstraint("amount >= 0", name="ck_payments_amount"),
        CheckConstraint(
            "length(currency) = 3 AND currency = upper(currency)", name="ck_payments_currency"
        ),
        ForeignKeyConstraint(
            ["user_id", "flight_booking_id"],
            ["flight_bookings.user_id", "flight_bookings.id"],
            name="fk_payments_flight_booking_owner",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["user_id", "hotel_booking_id"],
            ["hotel_bookings.user_id", "hotel_bookings.id"],
            name="fk_payments_hotel_booking_owner",
            ondelete="RESTRICT",
        ),
        Index("ix_payments_user_created", "user_id", "created_at"),
        UniqueConstraint("provider", "provider_payment_id", name="uq_payments_provider_ref"),
        UniqueConstraint("provider", "razorpay_order_id", name="uq_payments_provider_order"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_payments_user_idempotency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    flight_booking_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    hotel_booking_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_payment_id: Mapped[str | None] = mapped_column(String(240))
    razorpay_order_id: Mapped[str | None] = mapped_column(String(240))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    payment_status: Mapped[PaymentStatus] = mapped_column(
        _enum(PaymentStatus, "payment_status"),
        nullable=False,
        default=PaymentStatus.PENDING,
        server_default=PaymentStatus.PENDING.value,
    )
    verification_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(160))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconciliation_required: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    refund_reference: Mapped[str | None] = mapped_column(String(240))
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    user: Mapped[User] = relationship(back_populates="payments", lazy="raise")
    flight_booking: Mapped[FlightBooking | None] = relationship(
        primaryjoin="Payment.flight_booking_id == FlightBooking.id",
        foreign_keys=[flight_booking_id],
        viewonly=True,
        lazy="raise",
    )
    hotel_booking: Mapped[HotelBooking | None] = relationship(
        primaryjoin="Payment.hotel_booking_id == HotelBooking.id",
        foreign_keys=[hotel_booking_id],
        viewonly=True,
        lazy="raise",
    )


class PaymentRefund(TimestampMixin, Base):
    __tablename__ = "payment_refunds"
    __table_args__ = (
        UniqueConstraint("payment_id", "idempotency_key", name="uq_payment_refunds_idempotency"),
        UniqueConstraint("provider", "provider_refund_id", name="uq_payment_refunds_provider_ref"),
        CheckConstraint("amount > 0", name="ck_payment_refunds_amount"),
        Index("ix_payment_refunds_payment_created", "payment_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_refund_id: Mapped[str | None] = mapped_column(String(240))
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    reconciliation_required: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    provider_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    payment: Mapped[Payment] = relationship(lazy="raise")


class PaymentStatusHistory(Base):
    __tablename__ = "payment_status_history"
    __table_args__ = (
        Index("ix_payment_status_history_payment_created", "payment_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False
    )
    previous_status: Mapped[str | None] = mapped_column(String(24))
    new_status: Mapped[str] = mapped_column(String(24), nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PaymentWebhookEvent(Base):
    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_payment_webhook_provider_event"),
        Index("ix_payment_webhook_events_created", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    event_id: Mapped[str] = mapped_column(String(240), nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    subject_id: Mapped[str | None] = mapped_column(String(240))
    processing_status: Mapped[str] = mapped_column(String(24), nullable=False, default="received")
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BackgroundJob(TimestampMixin, Base):
    """Durable, user-scoped status for work delegated to Celery."""

    __tablename__ = "background_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'retrying', 'cancelled')",
            name="ck_background_jobs_status",
        ),
        UniqueConstraint("user_id", "idempotency_key", name="uq_background_jobs_idempotency"),
        Index("ix_background_jobs_user_created", "user_id", "created_at"),
        Index("ix_background_jobs_status_created", "status", "created_at"),
        Index("ix_background_jobs_task_identifier", "task_identifier"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    task_type: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    task_identifier: Mapped[str | None] = mapped_column(String(80))
    resource_type: Mapped[str] = mapped_column(String(80), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String(80))
    safe_error_message: Mapped[str | None] = mapped_column(String(240))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OutboxEvent(TimestampMixin, Base):
    """PostgreSQL outbox records published to Celery after commit."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("event_key", name="uq_outbox_events_event_key"),
        Index("ix_outbox_events_pending", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    dispatch_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(80))


class BookingStatusHistory(Base):
    __tablename__ = "booking_status_history"
    __table_args__ = (
        CheckConstraint(
            "(flight_booking_id IS NULL) <> (hotel_booking_id IS NULL)",
            name="ck_booking_status_history_exactly_one_booking",
        ),
        CheckConstraint("length(reason) <= 500", name="ck_booking_status_history_reason_length"),
        CheckConstraint(
            "new_status IN ('pending', 'price_verification', 'payment_pending', "
            "'booking_in_progress', 'confirmed', 'failed', 'cancellation_pending', "
            "'cancelled', 'modification_pending')",
            name="ck_booking_status_history_new_status",
        ),
        CheckConstraint(
            "previous_status IS NULL OR previous_status IN ('pending', 'price_verification', "
            "'payment_pending', 'booking_in_progress', 'confirmed', 'failed', "
            "'cancellation_pending', 'cancelled', 'modification_pending')",
            name="ck_booking_status_history_previous_status",
        ),
        Index("ix_booking_status_history_flight_created", "flight_booking_id", "created_at"),
        Index("ix_booking_status_history_hotel_created", "hotel_booking_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    flight_booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("flight_bookings.id", ondelete="RESTRICT")
    )
    hotel_booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("hotel_bookings.id", ondelete="RESTRICT")
    )
    previous_status: Mapped[str | None] = mapped_column(String(32))
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    flight_booking: Mapped[FlightBooking | None] = relationship(lazy="raise")
    hotel_booking: Mapped[HotelBooking | None] = relationship(lazy="raise")


class RefreshToken(Base):
    """One hashed refresh token in a revocable, rotating token family."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        UniqueConstraint("jti", name="uq_refresh_tokens_jti"),
        UniqueConstraint("token_hash", name="uq_refresh_tokens_hash"),
        Index("ix_refresh_tokens_user_expires", "user_id", "expires_at"),
        Index("ix_refresh_tokens_family", "family_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    jti: Mapped[str] = mapped_column(String(36), nullable=False)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by_token_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("refresh_tokens.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="refresh_tokens", lazy="raise")
    replaced_by: Mapped[RefreshToken | None] = relationship(
        remote_side="RefreshToken.id", lazy="raise"
    )
