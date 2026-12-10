"""Booking execution checks use only mocked provider operations."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.core.exceptions import AppError
from app.db.models import (
    FlightOffer,
    HotelOffer,
    Passenger,
    PassengerType,
    PriceVerification,
    PriceVerificationStatus,
    User,
)
from app.providers.errors import ProviderTimeout
from app.schemas.bookings import FlightBookingCreate, HotelBookingCreate, HotelGuestInput
from app.services.booking_execution import FlightBookingService, HotelBookingService
from app.services.security import hash_password


async def flight_booking_fixture(session):
    user = User(
        email=f"booking-{uuid4()}@example.com",
        hashed_password=hash_password("Test-password-125!"),
        full_name="Test Booker",
    )
    session.add(user)
    await session.flush()
    offer = FlightOffer(
        user_id=user.id,
        provider="duffel",
        provider_offer_id="off_test_hold",
        origin="DEL",
        destination="LHR",
        departure_datetime=datetime.now(UTC) + timedelta(days=20),
        arrival_datetime=datetime.now(UTC) + timedelta(days=20, hours=8),
        price=Decimal("400.00"),
        currency="USD",
        provider_metadata={"search": {"adults": 1, "children": 0, "infants": 0}},
    )
    session.add(offer)
    await session.flush()
    verification = PriceVerification(
        user_id=user.id,
        flight_offer_id=offer.id,
        provider="duffel",
        offer_type="flight",
        status=PriceVerificationStatus.VERIFIED,
        original_price=Decimal("400.00"),
        original_currency="USD",
        verified_price=Decimal("400.00"),
        verified_currency="USD",
        verified_at=datetime.now(UTC),
        valid_until=datetime.now(UTC) + timedelta(minutes=5),
        availability_status="available",
        approval_status="not_required",
        provider_details={"payment_requirements": {"requires_instant_payment": False}},
    )
    session.add(verification)
    passenger = Passenger(
        user_id=user.id,
        first_name="Asha",
        last_name="Traveler",
        date_of_birth=date(1990, 1, 1),
        passenger_type=PassengerType.ADULT,
        title="ms",
        gender="f",
        email="asha@example.com",
        phone_number="+911234567890",
    )
    session.add(passenger)
    await session.flush()
    request = FlightBookingCreate(
        offer_id=offer.id,
        verification_id=verification.id,
        verified_price=Decimal("400.00"),
        currency="USD",
        passenger_ids=[passenger.id],
    )
    return user, request


async def test_flight_booking_idempotency_reuses_one_mocked_supplier_order(db_session):
    user, request = await flight_booking_fixture(db_session)
    flights = SimpleNamespace(
        create_order=AsyncMock(
            return_value={"id": "ord_test_hold", "live_mode": False, "available_actions": []}
        )
    )
    service = FlightBookingService(db_session, SimpleNamespace(flights=flights))

    first = await service.create(user=user, request=request, idempotency_key="test-key-123")
    repeated = await service.create(user=user, request=request, idempotency_key="test-key-123")

    assert first["booking_id"] == repeated["booking_id"]
    assert first["booking_status"] == "payment_pending"
    assert first["provider_booking_id"] == "ord_test_hold"
    assert first["payment_status"] == "pending"
    flights.create_order.assert_awaited_once()


async def test_flight_booking_timeout_is_uncertain_and_same_key_never_resubmits(db_session):
    user, request = await flight_booking_fixture(db_session)
    flights = SimpleNamespace(
        create_order=AsyncMock(side_effect=ProviderTimeout("duffel", "timeout"))
    )
    service = FlightBookingService(db_session, SimpleNamespace(flights=flights))

    first = await service.create(user=user, request=request, idempotency_key="timeout-key-123")
    repeated = await service.create(user=user, request=request, idempotency_key="timeout-key-123")

    assert first["workflow_status"] == "reconciliation_required"
    assert repeated["booking_id"] == first["booking_id"]
    flights.create_order.assert_awaited_once()

    changed = request.model_copy(update={"verified_price": Decimal("401.00")})
    with pytest.raises(AppError) as error:
        await service.create(user=user, request=changed, idempotency_key="timeout-key-123")
    assert error.value.code == "idempotency_conflict"


async def test_hotel_booking_requires_sandbox_confirmation_and_records_supplier_result(db_session):
    user = User(
        email=f"hotel-{uuid4()}@example.com",
        hashed_password=hash_password("Test-password-125!"),
        full_name="Hotel Booker",
    )
    db_session.add(user)
    await db_session.flush()
    offer = HotelOffer(
        user_id=user.id,
        provider="liteapi",
        provider_offer_id="rate_test",
        hotel_name="Test Hotel",
        destination="Paris",
        check_in=date.today() + timedelta(days=30),
        check_out=date.today() + timedelta(days=32),
        room_count=1,
        guest_count=1,
        price=Decimal("200.00"),
        currency="EUR",
    )
    db_session.add(offer)
    await db_session.flush()
    verification = PriceVerification(
        user_id=user.id,
        hotel_offer_id=offer.id,
        provider="liteapi",
        offer_type="hotel",
        status=PriceVerificationStatus.VERIFIED,
        original_price=Decimal("200.00"),
        original_currency="EUR",
        verified_price=Decimal("200.00"),
        verified_currency="EUR",
        verified_at=datetime.now(UTC),
        valid_until=datetime.now(UTC) + timedelta(minutes=5),
        availability_status="available",
        provider_reference="pre_test",
        provider_details={"sandbox": True, "payment_types": ["ACC_CREDIT_CARD"]},
        approval_status="not_required",
    )
    db_session.add(verification)
    await db_session.flush()
    request = HotelBookingCreate(
        offer_id=offer.id,
        verification_id=verification.id,
        verified_price=Decimal("200.00"),
        currency="EUR",
        guests=[
            HotelGuestInput(
                occupancy_number=1,
                first_name="Mina",
                last_name="Guest",
                email="mina@example.com",
            )
        ],
        confirm_booking=True,
    )
    hotels = SimpleNamespace(
        book_rate=AsyncMock(
            return_value={"bookingId": "hotel_test", "status": "CONFIRMED", "sandbox": True}
        )
    )
    settings = Settings(_env_file=None, liteapi_sandbox_booking_enabled=True)
    service = HotelBookingService(db_session, SimpleNamespace(hotels=hotels), settings)

    result = await service.create(user=user, request=request, idempotency_key="hotel-key-123")

    assert result["booking_status"] == "confirmed"
    assert result["provider_booking_id"] == "hotel_test"
    hotels.book_rate.assert_awaited_once()
