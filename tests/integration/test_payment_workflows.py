"""Payment workflow integration tests use fake gateway responses only."""

import hashlib
import hmac
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.exceptions import AppError
from app.db.models import (
    HotelBooking,
    HotelBookingStatus,
    HotelOffer,
    Payment,
    PaymentRefund,
    PaymentStatus,
    PaymentWebhookEvent,
    User,
)
from app.providers.razorpay import RazorpayProvider
from app.services.payments import (
    PaymentRefundService,
    PaymentService,
    PaymentVerificationService,
    PaymentWebhookService,
)
from app.services.security import hash_password


def razorpay_settings():
    return Settings(
        _env_file=None,
        payment_provider="razorpay",
        razorpay_key_id="rzp_test_integration",
        razorpay_key_secret="test-api-secret",
        razorpay_webhook_secret="test-webhook-secret",
    )


async def seed_booking(session, *, status=HotelBookingStatus.CONFIRMED, metadata=None):
    user = User(
        email=f"pay-{uuid4()}@example.com",
        hashed_password=hash_password("Test-password-125!"),
        full_name="Payment Test",
    )
    session.add(user)
    await session.flush()
    offer = HotelOffer(
        user_id=user.id,
        provider="liteapi",
        provider_offer_id=f"rate_{uuid4().hex}",
        hotel_name="Payment Test Hotel",
        destination="Singapore",
        check_in=date.today() + timedelta(days=30),
        check_out=date.today() + timedelta(days=32),
        room_count=1,
        guest_count=1,
        price=Decimal("100.00"),
        currency="INR",
    )
    session.add(offer)
    await session.flush()
    booking = HotelBooking(
        user_id=user.id,
        provider="liteapi",
        provider_booking_id=f"hotel_{uuid4().hex}",
        offer_id=offer.id,
        booking_status=status,
        total_amount=Decimal("100.00"),
        currency="INR",
        payment_status=PaymentStatus.PENDING,
        idempotency_key=f"booking-{uuid4().hex}",
        provider_metadata=metadata or {"sandbox": True, "payment_status": "pending"},
    )
    session.add(booking)
    await session.flush()
    return user, booking


async def seed_payment(session, *, status=PaymentStatus.PENDING):
    user, booking = await seed_booking(session)
    payment = Payment(
        user_id=user.id,
        hotel_booking_id=booking.id,
        provider="razorpay",
        razorpay_order_id=f"order_{uuid4().hex}",
        provider_payment_id=None,
        amount=Decimal("100.00"),
        currency="INR",
        payment_status=status,
        idempotency_key=f"payment-{uuid4().hex}",
        provider_metadata={"receipt": f"p_{uuid4().hex}"},
    )
    session.add(payment)
    await session.flush()
    return user, booking, payment


async def test_payment_order_is_blocked_until_supplier_settlement_is_integrated(db_session):
    user, booking = await seed_booking(db_session)
    gateway = SimpleNamespace(create_order=AsyncMock())
    providers = SimpleNamespace(payments=gateway)

    with pytest.raises(AppError) as error:
        await PaymentService(db_session, providers, razorpay_settings()).create_order(
            user.id, booking.id, "payment-key-123"
        )

    assert error.value.code == "supplier_payment_coordination_unavailable"
    gateway.create_order.assert_not_awaited()
    assert await db_session.scalar(select(Payment).where(Payment.user_id == user.id)) is None


async def test_checkout_verification_fetches_provider_and_keeps_booking_status_separate(db_session):
    user, booking, payment = await seed_payment(db_session)
    fetch_payment = AsyncMock(
        return_value={
            "id": "pay_verified",
            "order_id": payment.razorpay_order_id,
            "amount": 10000,
            "currency": "INR",
            "status": "captured",
            "captured": True,
            "method": "upi",
        }
    )
    providers = SimpleNamespace(payments=SimpleNamespace(fetch_payment=fetch_payment))
    signature = hmac.new(
        b"test-api-secret",
        f"{payment.razorpay_order_id}|pay_verified".encode(),
        hashlib.sha256,
    ).hexdigest()

    result = await PaymentVerificationService(db_session, providers, razorpay_settings()).verify(
        user.id,
        order_id=payment.razorpay_order_id,
        payment_id="pay_verified",
        signature=signature,
    )

    assert result["payment_status"] == "captured"
    assert result["verification_status"] == "verified"
    assert result["booking_id"] == booking.id
    assert booking.booking_status == HotelBookingStatus.CONFIRMED
    assert booking.payment_status == PaymentStatus.PENDING
    fetch_payment.assert_awaited_once_with("pay_verified")


async def test_invalid_checkout_signature_never_fetches_or_changes_payment(db_session):
    user, _, payment = await seed_payment(db_session)
    fetch_payment = AsyncMock()
    providers = SimpleNamespace(payments=SimpleNamespace(fetch_payment=fetch_payment))

    with pytest.raises(AppError) as error:
        await PaymentVerificationService(db_session, providers, razorpay_settings()).verify(
            user.id,
            order_id=payment.razorpay_order_id,
            payment_id="pay_fake",
            signature="0" * 64,
        )

    assert error.value.code == "invalid_payment_signature"
    fetch_payment.assert_not_awaited()
    assert payment.payment_status == PaymentStatus.PENDING


async def test_webhook_deduplicates_events_and_ignores_out_of_order_failure(db_session):
    user, _, payment = await seed_payment(db_session)
    providers = SimpleNamespace(payments=SimpleNamespace())
    service = PaymentWebhookService(db_session, providers, razorpay_settings())

    async def send(event_id, event_type, status):
        body = json.dumps(
            {
                "event": event_type,
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_webhook",
                            "order_id": payment.razorpay_order_id,
                            "amount": 10000,
                            "currency": "INR",
                            "status": status,
                        }
                    }
                },
            },
            separators=(",", ":"),
        ).encode()
        signature = hmac.new(b"test-webhook-secret", body, hashlib.sha256).hexdigest()
        return await service.process(body, signature=signature, event_id=event_id)

    first = await send("evt-captured", "payment.captured", "captured")
    duplicate = await send("evt-captured", "payment.captured", "captured")
    out_of_order = await send("evt-failed-late", "payment.failed", "failed")

    assert first["accepted"] and not first["duplicate"]
    assert duplicate["duplicate"] is True
    assert out_of_order["accepted"]
    assert payment.payment_status == PaymentStatus.CAPTURED
    assert payment.provider_payment_id == "pay_webhook"
    assert await db_session.scalar(
        select(PaymentWebhookEvent).where(PaymentWebhookEvent.event_id == "evt-captured")
    )


async def test_invalid_webhook_signature_is_rejected(db_session):
    providers = SimpleNamespace(payments=SimpleNamespace())
    service = PaymentWebhookService(db_session, providers, razorpay_settings())
    with pytest.raises(AppError) as error:
        await service.process(
            b'{"event":"payment.captured"}', signature="0" * 64, event_id="evt-invalid"
        )
    assert error.value.code == "invalid_webhook"


async def test_refund_is_idempotent_and_updates_payment_only_from_gateway_result(db_session):
    user, _, payment = await seed_payment(db_session, status=PaymentStatus.CAPTURED)
    payment.provider_payment_id = "pay_captured"
    create_refund = AsyncMock(
        return_value={
            "id": "rfnd_partial",
            "payment_id": "pay_captured",
            "amount": 2500,
            "status": "processed",
        }
    )
    service = PaymentRefundService(
        db_session, SimpleNamespace(payments=SimpleNamespace(create_refund=create_refund))
    )

    first = await service.create(
        user.id, payment.id, amount=Decimal("25.00"), idempotency_key="refund-key-123"
    )
    repeated = await service.create(
        user.id, payment.id, amount=Decimal("25.00"), idempotency_key="refund-key-123"
    )

    assert first["refund_id"] == repeated["refund_id"]
    assert first["status"] == "processed"
    assert payment.payment_status == PaymentStatus.PARTIALLY_REFUNDED
    create_refund.assert_awaited_once()
    assert await db_session.scalar(
        select(PaymentRefund).where(PaymentRefund.payment_id == payment.id)
    )

    with pytest.raises(AppError) as error:
        await service.create(
            user.id, payment.id, amount=Decimal("30.00"), idempotency_key="refund-key-123"
        )
    assert error.value.code == "idempotency_conflict"
