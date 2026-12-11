"""Explicit SQLAlchemy repositories; methods do not commit caller transactions."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    BookingStatusHistory,
    Conversation,
    FlightBooking,
    FlightOffer,
    HotelBooking,
    HotelGuest,
    HotelOffer,
    Itinerary,
    Message,
    Passenger,
    Payment,
    TravelPreference,
    Trip,
    User,
)

Record = TypeVar("Record")


class Repository[Record]:
    """Small shared pagination/flush helpers for concrete domain repositories."""

    model: type[Record]

    async def _get(self, session: AsyncSession, record_id: uuid.UUID) -> Record | None:
        return await session.get(self.model, record_id)

    async def _page(
        self,
        session: AsyncSession,
        statement: Select[Any],
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[Record], int]:
        offset = max(0, offset)
        limit = min(max(1, limit), 100)
        count_query = select(func.count()).select_from(statement.order_by(None).subquery())
        total = int(await session.scalar(count_query) or 0)
        records = list((await session.scalars(statement.offset(offset).limit(limit))).all())
        return records, total

    async def _add(self, session: AsyncSession, record: Record) -> Record:
        session.add(record)
        await session.flush()
        return record

    async def _update(
        self, session: AsyncSession, record: Record, values: dict[str, Any]
    ) -> Record:
        for field, value in values.items():
            setattr(record, field, value)
        await session.flush()
        return record


class UserRepository(Repository[User]):
    model = User

    async def get_by_id(self, session: AsyncSession, user_id: uuid.UUID) -> User | None:
        return await self._get(session, user_id)

    async def get_by_email(self, session: AsyncSession, email: str) -> User | None:
        return await session.scalar(select(User).where(User.email == email.strip().casefold()))

    async def create(
        self, session: AsyncSession, *, email: str, hashed_password: str, full_name: str
    ) -> User:
        return await self._add(
            session,
            User(email=email, hashed_password=hashed_password, full_name=full_name.strip()),
        )

    async def list_page(
        self, session: AsyncSession, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[User], int]:
        return await self._page(
            session, select(User).order_by(User.created_at.desc()), offset=offset, limit=limit
        )

    async def update(self, session: AsyncSession, user: User, values: dict[str, Any]) -> User:
        return await self._update(session, user, values)


class TravelPreferenceRepository(Repository[TravelPreference]):
    model = TravelPreference

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID
    ) -> TravelPreference | None:
        return await session.scalar(
            select(TravelPreference).where(TravelPreference.user_id == user_id)
        )

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, values: dict[str, Any]
    ) -> TravelPreference:
        return await self._add(session, TravelPreference(user_id=user_id, **values))

    async def update_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, values: dict[str, Any]
    ) -> TravelPreference | None:
        record = await self.get_for_user(session, user_id)
        return await self._update(session, record, values) if record else None


class ConversationRepository(Repository[Conversation]):
    model = Conversation

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> Conversation | None:
        return await session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.user_id == user_id
            )
        )

    async def list_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[Conversation], int]:
        statement = (
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, title: str | None
    ) -> Conversation:
        return await self._add(session, Conversation(user_id=user_id, title=title))

    async def update_for_user(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        values: dict[str, Any],
    ) -> Conversation | None:
        record = await self.get_for_user(session, user_id, conversation_id)
        return await self._update(session, record, values) if record else None


class MessageRepository(Repository[Message]):
    model = Message

    async def get_agent_response_by_idempotency_key(
        self, session: AsyncSession, user_id: uuid.UUID, key: str
    ) -> Message | None:
        """Find a prior completed agent turn using a client retry key."""
        return await session.scalar(
            select(Message)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(
                Conversation.user_id == user_id,
                Message.role == "assistant",
                Message.provider_metadata["agent_idempotency_key"].as_string() == key,
            )
            .order_by(Message.created_at.desc())
            .limit(1)
        )

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, message_id: uuid.UUID
    ) -> Message | None:
        return await session.scalar(
            select(Message)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(Message.id == message_id, Conversation.user_id == user_id)
        )

    async def list_for_conversation(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[Message], int]:
        statement = (
            select(Message)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .order_by(Message.created_at, Message.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def list_recent_for_conversation(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        limit: int = 20,
    ) -> list[Message]:
        """Load the newest bounded, visible conversation messages for one owner."""
        statement = (
            select(Message)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
                Message.role.in_(("user", "assistant", "tool")),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(min(max(limit, 1), 40))
        )
        records = list((await session.scalars(statement)).all())
        records.reverse()
        return records

    async def create_for_conversation(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        role: str,
        content: str,
        provider_metadata: dict[str, Any] | None = None,
        created_at: datetime | None = None,
    ) -> Message | None:
        owner = await session.scalar(
            select(Conversation.id).where(
                Conversation.id == conversation_id, Conversation.user_id == user_id
            )
        )
        if owner is None:
            return None
        record = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            provider_metadata=provider_metadata or {},
            created_at=created_at or datetime.now(UTC),
        )
        return await self._add(session, record)


class TripRepository(Repository[Trip]):
    model = Trip

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, trip_id: uuid.UUID
    ) -> Trip | None:
        return await session.scalar(select(Trip).where(Trip.id == trip_id, Trip.user_id == user_id))

    async def list_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[Trip], int]:
        statement = (
            select(Trip).where(Trip.user_id == user_id).order_by(Trip.created_at.desc(), Trip.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, values: dict[str, Any]
    ) -> Trip:
        return await self._add(session, Trip(user_id=user_id, **values))

    async def update_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, trip_id: uuid.UUID, values: dict[str, Any]
    ) -> Trip | None:
        record = await self.get_for_user(session, user_id, trip_id)
        return await self._update(session, record, values) if record else None


class ItineraryRepository(Repository[Itinerary]):
    model = Itinerary

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, itinerary_id: uuid.UUID
    ) -> Itinerary | None:
        return await session.scalar(
            select(Itinerary)
            .join(Trip, Itinerary.trip_id == Trip.id)
            .where(Itinerary.id == itinerary_id, Trip.user_id == user_id)
        )

    async def list_for_trip(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        trip_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
        version: int | None = None,
    ) -> tuple[list[Itinerary], int]:
        if version is None:
            version = await session.scalar(
                select(func.max(Itinerary.version))
                .join(Trip, Itinerary.trip_id == Trip.id)
                .where(Trip.id == trip_id, Trip.user_id == user_id)
            )
        if version is None:
            return [], 0
        statement = (
            select(Itinerary)
            .join(Trip, Itinerary.trip_id == Trip.id)
            .where(
                Trip.id == trip_id,
                Trip.user_id == user_id,
                Itinerary.version == version,
            )
            .order_by(Itinerary.day_number)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def latest_version_for_trip(
        self, session: AsyncSession, user_id: uuid.UUID, trip_id: uuid.UUID
    ) -> int:
        version = await session.scalar(
            select(func.max(Itinerary.version))
            .join(Trip, Itinerary.trip_id == Trip.id)
            .where(Trip.id == trip_id, Trip.user_id == user_id)
        )
        return version or 0

    async def create_for_trip(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        trip_id: uuid.UUID,
        values: dict[str, Any],
    ) -> Itinerary | None:
        trip_exists = await session.scalar(
            select(Trip.id).where(Trip.id == trip_id, Trip.user_id == user_id)
        )
        if trip_exists is None:
            return None
        return await self._add(session, Itinerary(trip_id=trip_id, **values))


class FlightOfferRepository(Repository[FlightOffer]):
    model = FlightOffer

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, offer_id: uuid.UUID
    ) -> FlightOffer | None:
        return await session.scalar(
            select(FlightOffer)
            .join(Trip, FlightOffer.trip_id == Trip.id)
            .where(FlightOffer.id == offer_id, Trip.user_id == user_id)
        )

    async def list_for_trip(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        trip_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[FlightOffer], int]:
        statement = (
            select(FlightOffer)
            .join(Trip, FlightOffer.trip_id == Trip.id)
            .where(Trip.id == trip_id, Trip.user_id == user_id)
            .order_by(FlightOffer.created_at.desc())
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, values: dict[str, Any]
    ) -> FlightOffer:
        trip_id = values.get("trip_id")
        if trip_id is not None and not await session.scalar(
            select(Trip.id).where(Trip.id == trip_id, Trip.user_id == user_id)
        ):
            raise ValueError("Trip not found")
        return await self._add(session, FlightOffer(**values))


class HotelOfferRepository(Repository[HotelOffer]):
    model = HotelOffer

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, offer_id: uuid.UUID
    ) -> HotelOffer | None:
        return await session.scalar(
            select(HotelOffer)
            .join(Trip, HotelOffer.trip_id == Trip.id)
            .where(HotelOffer.id == offer_id, Trip.user_id == user_id)
        )

    async def list_for_trip(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        trip_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[HotelOffer], int]:
        statement = (
            select(HotelOffer)
            .join(Trip, HotelOffer.trip_id == Trip.id)
            .where(Trip.id == trip_id, Trip.user_id == user_id)
            .order_by(HotelOffer.created_at.desc())
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, values: dict[str, Any]
    ) -> HotelOffer:
        trip_id = values.get("trip_id")
        if trip_id is not None and not await session.scalar(
            select(Trip.id).where(Trip.id == trip_id, Trip.user_id == user_id)
        ):
            raise ValueError("Trip not found")
        return await self._add(session, HotelOffer(**values))


class FlightBookingRepository(Repository[FlightBooking]):
    model = FlightBooking

    async def get_for_user(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> FlightBooking | None:
        statement = select(FlightBooking).where(
            FlightBooking.id == booking_id, FlightBooking.user_id == user_id
        )
        if for_update:
            statement = statement.with_for_update()
        return await session.scalar(statement)

    async def list_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[FlightBooking], int]:
        statement = (
            select(FlightBooking)
            .where(FlightBooking.user_id == user_id)
            .order_by(FlightBooking.created_at.desc(), FlightBooking.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, values: dict[str, Any]
    ) -> FlightBooking:
        return await self._add(session, FlightBooking(user_id=user_id, **values))

    async def get_by_idempotency_key(
        self, session: AsyncSession, user_id: uuid.UUID, idempotency_key: str
    ) -> FlightBooking | None:
        return await session.scalar(
            select(FlightBooking).where(
                FlightBooking.user_id == user_id,
                FlightBooking.idempotency_key == idempotency_key,
            )
        )

    async def update_provider_result(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        provider_booking_id: str | None,
        booking_reference: str | None,
    ) -> FlightBooking | None:
        booking = await self.get_for_user(session, user_id, booking_id)
        if booking is None:
            return None
        booking.provider_booking_id = provider_booking_id
        booking.booking_reference = booking_reference
        await session.flush()
        return booking


class HotelBookingRepository(Repository[HotelBooking]):
    model = HotelBooking

    async def get_for_user(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> HotelBooking | None:
        statement = select(HotelBooking).where(
            HotelBooking.id == booking_id, HotelBooking.user_id == user_id
        )
        if for_update:
            statement = statement.with_for_update()
        return await session.scalar(statement)

    async def list_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[HotelBooking], int]:
        statement = (
            select(HotelBooking)
            .where(HotelBooking.user_id == user_id)
            .order_by(HotelBooking.created_at.desc(), HotelBooking.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, values: dict[str, Any]
    ) -> HotelBooking:
        return await self._add(session, HotelBooking(user_id=user_id, **values))

    async def get_by_idempotency_key(
        self, session: AsyncSession, user_id: uuid.UUID, idempotency_key: str
    ) -> HotelBooking | None:
        return await session.scalar(
            select(HotelBooking).where(
                HotelBooking.user_id == user_id,
                HotelBooking.idempotency_key == idempotency_key,
            )
        )

    async def update_provider_result(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        provider_booking_id: str | None,
        booking_reference: str | None,
    ) -> HotelBooking | None:
        booking = await self.get_for_user(session, user_id, booking_id)
        if booking is None:
            return None
        booking.provider_booking_id = provider_booking_id
        booking.booking_reference = booking_reference
        await session.flush()
        return booking


class PassengerRepository(Repository[Passenger]):
    model = Passenger

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, passenger_id: uuid.UUID
    ) -> Passenger | None:
        return await session.scalar(
            select(Passenger)
            .join(FlightBooking, Passenger.flight_booking_id == FlightBooking.id)
            .where(Passenger.id == passenger_id, FlightBooking.user_id == user_id)
        )

    async def list_for_booking(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[Passenger], int]:
        statement = (
            select(Passenger)
            .join(FlightBooking, Passenger.flight_booking_id == FlightBooking.id)
            .where(FlightBooking.id == booking_id, FlightBooking.user_id == user_id)
            .order_by(Passenger.created_at, Passenger.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_booking(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        values: dict[str, Any],
    ) -> Passenger | None:
        owned = await session.scalar(
            select(FlightBooking.id).where(
                FlightBooking.id == booking_id, FlightBooking.user_id == user_id
            )
        )
        if owned is None:
            return None
        return await self._add(session, Passenger(flight_booking_id=booking_id, **values))


class HotelGuestRepository(Repository[HotelGuest]):
    model = HotelGuest

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, guest_id: uuid.UUID
    ) -> HotelGuest | None:
        return await session.scalar(
            select(HotelGuest)
            .join(HotelBooking, HotelGuest.hotel_booking_id == HotelBooking.id)
            .where(HotelGuest.id == guest_id, HotelBooking.user_id == user_id)
        )

    async def list_for_booking(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[HotelGuest], int]:
        statement = (
            select(HotelGuest)
            .join(HotelBooking, HotelGuest.hotel_booking_id == HotelBooking.id)
            .where(HotelBooking.id == booking_id, HotelBooking.user_id == user_id)
            .order_by(HotelGuest.created_at, HotelGuest.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_booking(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        values: dict[str, Any],
    ) -> HotelGuest | None:
        owned = await session.scalar(
            select(HotelBooking.id).where(
                HotelBooking.id == booking_id, HotelBooking.user_id == user_id
            )
        )
        if owned is None:
            return None
        return await self._add(session, HotelGuest(hotel_booking_id=booking_id, **values))


class PaymentRepository(Repository[Payment]):
    model = Payment

    async def get_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, payment_id: uuid.UUID
    ) -> Payment | None:
        return await session.scalar(
            select(Payment).where(Payment.id == payment_id, Payment.user_id == user_id)
        )

    async def list_for_user(
        self, session: AsyncSession, user_id: uuid.UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[Payment], int]:
        statement = (
            select(Payment)
            .where(Payment.user_id == user_id)
            .order_by(Payment.created_at.desc(), Payment.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def create_for_user(
        self, session: AsyncSession, *, user_id: uuid.UUID, values: dict[str, Any]
    ) -> Payment:
        return await self._add(session, Payment(user_id=user_id, **values))


class BookingStatusHistoryRepository(Repository[BookingStatusHistory]):
    model = BookingStatusHistory

    async def list_for_flight_booking(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[BookingStatusHistory], int]:
        statement = (
            select(BookingStatusHistory)
            .join(FlightBooking, BookingStatusHistory.flight_booking_id == FlightBooking.id)
            .where(FlightBooking.id == booking_id, FlightBooking.user_id == user_id)
            .order_by(BookingStatusHistory.created_at, BookingStatusHistory.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)

    async def list_for_hotel_booking(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        booking_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[BookingStatusHistory], int]:
        statement = (
            select(BookingStatusHistory)
            .join(HotelBooking, BookingStatusHistory.hotel_booking_id == HotelBooking.id)
            .where(HotelBooking.id == booking_id, HotelBooking.user_id == user_id)
            .order_by(BookingStatusHistory.created_at, BookingStatusHistory.id)
        )
        return await self._page(session, statement, offset=offset, limit=limit)


def paginate_response[Record](
    records: Sequence[Record], total: int, offset: int, limit: int
) -> dict[str, Any]:
    """Build the shared bounded page envelope expected by API schemas."""
    return {"items": list(records), "total": total, "offset": offset, "limit": limit}
