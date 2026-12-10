"""PostgreSQL-backed integrity and workflow tests (isolated DB from conftest)."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.db.models import (
    BookingStatusHistory,
    Conversation,
    FlightBooking,
    FlightBookingStatus,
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
from app.db.repositories import TripRepository, UserRepository
from app.schemas.travel import FlightOfferCreate
from app.services.booking_workflows import BookingWorkflow, InvalidTransition, TripWorkflow
from app.services.security import hash_password, verify_password


async def make_user(session, email: str = "person@example.com") -> User:
    return await UserRepository().create(
        session,
        email=email,
        hashed_password=hash_password("Correct-horse-battery-52!"),
        full_name="Test User",
    )


async def make_trip(session, user_id: uuid.UUID) -> Trip:
    return await TripRepository().create_for_user(
        session,
        user_id=user_id,
        values={
            "name": "Test trip",
            "origin": "DEL",
            "destination": "LHR",
            "departure_date": date(2030, 5, 10),
            "return_date": date(2030, 5, 15),
            "estimated_budget": Decimal("1234.56"),
        },
    )


def test_argon2_password_hash_is_salted_and_verifiable() -> None:
    first = hash_password("Correct-horse-battery-52!")
    second = hash_password("Correct-horse-battery-52!")
    assert first != second
    assert first.startswith("$argon2id$")
    assert verify_password("Correct-horse-battery-52!", first)
    assert not verify_password("Wrong-password-61!", first)
    assert not verify_password("anything", "malformed")


def test_flight_offer_schema_requires_aware_valid_schedule() -> None:
    payload = {
        "provider": "mock",
        "provider_offer_id": "offer",
        "origin": "DEL",
        "destination": "LHR",
        "departure_datetime": "2030-05-10T00:00:00",
        "arrival_datetime": "2030-05-10T06:00:00Z",
        "price": "12.34",
        "currency": "usd",
    }
    with pytest.raises(ValueError, match="timezone"):
        FlightOfferCreate.model_validate(payload)
    payload["departure_datetime"] = "2030-05-10T00:00:00Z"
    payload["arrival_datetime"] = "2030-05-10T00:00:00Z"
    with pytest.raises(ValueError, match="after departure"):
        FlightOfferCreate.model_validate(payload)


async def test_models_repositories_relationships_precision_and_rollback(db_session) -> None:
    user = await make_user(db_session, "  TEST@Example.com ")
    user_id = user.id
    assert user.email == "test@example.com"
    trip = await make_trip(db_session, user.id)
    assert trip.estimated_budget == Decimal("1234.56")

    loaded = await db_session.scalar(
        select(User).options(selectinload(User.trips)).where(User.id == user.id)
    )
    assert loaded and loaded.trips[0].id == trip.id
    assert await TripRepository().get_for_user(db_session, user.id, trip.id)

    await db_session.rollback()
    assert (
        await db_session.scalar(select(func.count()).select_from(User).where(User.id == user_id))
        == 0
    )


async def test_user_repository_pagination_is_bounded_and_scoped(db_session) -> None:
    repository = UserRepository()
    owner = await make_user(db_session)
    await make_user(db_session, "second@example.com")
    records, total = await repository.list_page(db_session, offset=0, limit=1)
    assert len(records) == 1
    assert total >= 2
    assert await repository.get_by_email(db_session, " PERSON@example.com ") == owner


async def test_trip_constraints_and_itinerary_workflow(db_session) -> None:
    user = await make_user(db_session)
    trip = await make_trip(db_session, user.id)
    workflow = TripWorkflow()
    with pytest.raises(ValueError, match="within the trip"):
        await workflow.add_itinerary_day(
            db_session,
            user_id=user.id,
            trip_id=trip.id,
            values={"day_number": 1, "date": date(2030, 5, 20), "title": "Outside"},
        )

    itinerary = await workflow.add_itinerary_day(
        db_session,
        user_id=user.id,
        trip_id=trip.id,
        values={"day_number": 1, "date": date(2030, 5, 10), "title": "Arrival"},
    )
    assert itinerary.trip_id == trip.id
    with pytest.raises(IntegrityError):
        db_session.add(
            Trip(
                user_id=user.id,
                name="Invalid dates",
                origin="A",
                destination="B",
                departure_date=date(2030, 5, 10),
                return_date=date(2030, 5, 9),
            )
        )
        await db_session.flush()


async def test_offer_booking_transitions_history_and_owner_scope(db_session) -> None:
    owner = await make_user(db_session)
    stranger = await make_user(db_session, "other@example.com")
    owner_id, stranger_id = owner.id, stranger.id
    trip = await make_trip(db_session, owner.id)
    offer = FlightOffer(
        trip_id=trip.id,
        provider="mock",
        provider_offer_id="offer-1",
        origin="DEL",
        destination="LHR",
        departure_datetime=datetime(2030, 5, 10, tzinfo=UTC),
        arrival_datetime=datetime(2030, 5, 10, 6, tzinfo=UTC),
        price=Decimal("450.25"),
        currency="USD",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        provider_metadata={"email": "private@example.com", "safe": "yes"},
    )
    db_session.add(offer)
    await db_session.flush()
    assert offer.provider_metadata == {"safe": "yes"}

    workflow = BookingWorkflow()
    booking = await workflow.create_flight_booking(
        db_session,
        user_id=owner_id,
        trip_id=trip.id,
        offer_id=offer.id,
        values={
            "provider": "mock",
            "total_amount": Decimal("450.25"),
            "currency": "USD",
            "idempotency_key": "req-1",
        },
    )
    assert booking.total_amount == Decimal("450.25")
    booking_id = booking.id
    await db_session.commit()
    await workflow.transition_flight(
        db_session,
        user_id=owner_id,
        booking_id=booking_id,
        new_status=FlightBookingStatus.PRICE_VERIFICATION,
    )
    with pytest.raises(InvalidTransition):
        await workflow.transition_flight(
            db_session,
            user_id=owner_id,
            booking_id=booking_id,
            new_status=FlightBookingStatus.CONFIRMED,
        )
    assert await workflow.flight_bookings.get_for_user(db_session, stranger_id, booking_id) is None
    history = await db_session.scalars(
        select(BookingStatusHistory).where(BookingStatusHistory.flight_booking_id == booking_id)
    )
    assert [entry.new_status for entry in history] == ["price_verification"]


async def test_payment_exactly_one_booking_and_owner_constraints(db_session) -> None:
    user = await make_user(db_session)
    trip = await make_trip(db_session, user.id)
    offer = FlightOffer(
        trip_id=trip.id,
        provider="mock",
        provider_offer_id="offer-payment",
        origin="DEL",
        destination="LHR",
        departure_datetime=datetime(2030, 5, 10, tzinfo=UTC),
        arrival_datetime=datetime(2030, 5, 10, 6, tzinfo=UTC),
        price=Decimal("2.00"),
        currency="USD",
    )
    db_session.add(offer)
    await db_session.flush()
    booking = FlightBooking(
        user_id=user.id,
        trip_id=trip.id,
        provider="mock",
        offer_id=offer.id,
        total_amount=Decimal("2.00"),
        currency="USD",
        idempotency_key="payment-test",
    )
    db_session.add(booking)
    await db_session.flush()
    db_session.add(
        Payment(
            user_id=user.id,
            provider="mock",
            amount=Decimal("2.00"),
            currency="USD",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_payment_cannot_cross_booking_owners(db_session) -> None:
    user = await make_user(db_session)
    other = await make_user(db_session, "other@example.com")
    trip = await make_trip(db_session, user.id)
    offer = FlightOffer(
        trip_id=trip.id,
        provider="mock",
        provider_offer_id="owner-check",
        origin="DEL",
        destination="LHR",
        departure_datetime=datetime(2030, 5, 10, tzinfo=UTC),
        arrival_datetime=datetime(2030, 5, 10, 6, tzinfo=UTC),
        price=Decimal("1.00"),
        currency="USD",
    )
    db_session.add(offer)
    await db_session.flush()
    booking = FlightBooking(
        user_id=user.id,
        trip_id=trip.id,
        provider="mock",
        offer_id=offer.id,
        total_amount=Decimal("1.00"),
        currency="USD",
        idempotency_key="owner-check",
    )
    db_session.add(booking)
    await db_session.flush()
    db_session.add(
        Payment(
            user_id=other.id,
            flight_booking_id=booking.id,
            provider="mock",
            amount=Decimal("1.00"),
            currency="USD",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_all_domain_models_persist_with_relationships(db_session) -> None:
    user = await make_user(db_session)
    trip = await make_trip(db_session, user.id)
    db_session.add(
        TravelPreference(
            user_id=user.id,
            preferred_currency="USD",
            dietary_preferences=["vegetarian"],
        )
    )
    conversation = Conversation(user_id=user.id, title="Planning")
    db_session.add(conversation)
    await db_session.flush()
    db_session.add(Message(conversation_id=conversation.id, role="user", content="Plan my trip"))
    db_session.add(
        Itinerary(
            trip_id=trip.id,
            day_number=1,
            date=date(2030, 5, 10),
            title="Arrival",
            activities=[{"name": "Check in"}],
        )
    )
    flight_offer = FlightOffer(
        trip_id=trip.id,
        provider="mock",
        provider_offer_id="all-flight",
        origin="DEL",
        destination="LHR",
        departure_datetime=datetime(2030, 5, 10, tzinfo=UTC),
        arrival_datetime=datetime(2030, 5, 10, 6, tzinfo=UTC),
        price=Decimal("100.00"),
        currency="USD",
    )
    hotel_offer = HotelOffer(
        trip_id=trip.id,
        provider="mock",
        provider_offer_id="all-hotel",
        hotel_name="Sample Hotel",
        destination="London",
        check_in=date(2030, 5, 10),
        check_out=date(2030, 5, 15),
        room_count=1,
        guest_count=1,
        price=Decimal("200.00"),
        currency="USD",
    )
    db_session.add_all([flight_offer, hotel_offer])
    await db_session.flush()
    flight_booking = FlightBooking(
        user_id=user.id,
        trip_id=trip.id,
        provider="mock",
        offer_id=flight_offer.id,
        total_amount=Decimal("100.00"),
        currency="USD",
        idempotency_key="all-flight-booking",
    )
    hotel_booking = HotelBooking(
        user_id=user.id,
        trip_id=trip.id,
        provider="mock",
        offer_id=hotel_offer.id,
        total_amount=Decimal("200.00"),
        currency="USD",
        idempotency_key="all-hotel-booking",
    )
    db_session.add_all([flight_booking, hotel_booking])
    await db_session.flush()
    db_session.add_all(
        [
            Passenger(flight_booking_id=flight_booking.id, first_name="A", last_name="Traveler"),
            HotelGuest(hotel_booking_id=hotel_booking.id, first_name="A", last_name="Traveler"),
            Payment(
                user_id=user.id,
                flight_booking_id=flight_booking.id,
                provider="mock",
                amount=Decimal("100.00"),
                currency="USD",
            ),
            Payment(
                user_id=user.id,
                hotel_booking_id=hotel_booking.id,
                provider="mock",
                amount=Decimal("200.00"),
                currency="USD",
            ),
            BookingStatusHistory(
                flight_booking_id=flight_booking.id,
                previous_status=None,
                new_status="pending",
            ),
            BookingStatusHistory(
                hotel_booking_id=hotel_booking.id,
                previous_status=None,
                new_status="pending",
            ),
        ]
    )
    await db_session.flush()

    assert await db_session.scalar(select(func.count()).select_from(Payment)) == 2
    assert await db_session.scalar(select(func.count()).select_from(BookingStatusHistory)) == 2
