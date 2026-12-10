"""Razorpay payment coordination, verification, webhook, refund, and reconciliation services."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.db.models import (
    FlightBooking,
    FlightBookingStatus,
    HotelBooking,
    HotelBookingStatus,
    Payment,
    PaymentRefund,
    PaymentStatus,
    PaymentStatusHistory,
    PaymentWebhookEvent,
)
from app.providers.errors import (
    ProviderError,
    ProviderOutcomeUnknown,
    ProviderResponseError,
    ProviderTimeout,
)
from app.providers.razorpay import RazorpayProvider
from app.providers.registry import ProviderRegistry

_CURRENCY_EXPONENT = {
    "AED": 2,
    "AUD": 2,
    "CAD": 2,
    "CHF": 2,
    "EUR": 2,
    "GBP": 2,
    "INR": 2,
    "JPY": 0,
    "MYR": 2,
    "NZD": 2,
    "SGD": 2,
    "USD": 2,
}


def amount_to_minor(amount: Decimal, currency: str) -> int:
    """Convert a Decimal to gateway subunits without float arithmetic or rounding."""
    code = currency.upper()
    exponent = _CURRENCY_EXPONENT.get(code)
    if exponent is None:
        raise AppError("Currency is not enabled for Razorpay", code="unsupported_currency")
    if not amount.is_finite() or amount <= 0:
        raise AppError("Payment amount must be positive", code="invalid_payment_amount")
    scaled = amount * (10**exponent)
    if scaled != scaled.to_integral_value():
        raise AppError(
            "Amount has more precision than the currency supports", code="invalid_payment_amount"
        )
    return int(scaled)


def _payment_read(payment: Payment) -> dict[str, Any]:
    return {
        "payment_id": payment.id,
        "booking_id": payment.flight_booking_id or payment.hotel_booking_id,
        "provider": payment.provider,
        "provider_order_id": payment.razorpay_order_id,
        "provider_payment_id": payment.provider_payment_id,
        "amount": payment.amount,
        "currency": payment.currency,
        "payment_status": payment.payment_status.value,
        "verification_status": payment.verification_status,
        "reconciliation_required": payment.reconciliation_required,
        "created_at": payment.created_at,
        "completed_at": payment.completed_at,
        "refund_reference": payment.refund_reference,
        "provider_details": payment.provider_metadata or {},
    }


def _refund_read(refund: PaymentRefund) -> dict[str, Any]:
    return {
        "refund_id": refund.id,
        "payment_id": refund.payment_id,
        "provider_refund_id": refund.provider_refund_id,
        "amount": refund.amount,
        "currency": refund.currency,
        "status": refund.status,
        "reconciliation_required": refund.reconciliation_required,
    }


async def _set_payment_status(
    session: AsyncSession,
    payment: Payment,
    target: PaymentStatus,
    *,
    source: str,
    reason: str | None = None,
) -> None:
    current = payment.payment_status
    if current == target:
        return
    terminal = {
        PaymentStatus.CAPTURED,
        PaymentStatus.PARTIALLY_REFUNDED,
        PaymentStatus.REFUNDED,
    }
    if current in terminal and target in {
        PaymentStatus.PENDING,
        PaymentStatus.AUTHORIZED,
        PaymentStatus.FAILED,
    }:
        return
    if current == PaymentStatus.REFUNDED and target == PaymentStatus.PARTIALLY_REFUNDED:
        return
    payment.payment_status = target
    if target == PaymentStatus.CAPTURED:
        payment.completed_at = payment.completed_at or datetime.now(UTC)
    session.add(
        PaymentStatusHistory(
            payment_id=payment.id,
            previous_status=current.value,
            new_status=target.value,
            source=source,
            reason=reason,
        )
    )


async def _recompute_refunded_status(session: AsyncSession, payment: Payment) -> None:
    await session.flush()
    refunded = await session.scalar(
        select(func.coalesce(func.sum(PaymentRefund.amount), 0)).where(
            PaymentRefund.payment_id == payment.id, PaymentRefund.status == "processed"
        )
    )
    target = (
        PaymentStatus.REFUNDED if refunded >= payment.amount else PaymentStatus.PARTIALLY_REFUNDED
    )
    await _set_payment_status(session, payment, target, source="refund")


class PaymentService:
    def __init__(
        self, session: AsyncSession, providers: ProviderRegistry, settings: Settings
    ) -> None:
        self.session = session
        self.providers = providers
        self.settings = settings

    async def create_order(
        self, user_id: UUID, booking_id: UUID, idempotency_key: str
    ) -> dict[str, Any]:
        existing = await self.session.scalar(
            select(Payment).where(
                Payment.user_id == user_id, Payment.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            linked_booking = existing.flight_booking_id or existing.hotel_booking_id
            if linked_booking != booking_id:
                raise AppError(
                    "Idempotency key was used for a different booking",
                    code="idempotency_conflict",
                    status_code=409,
                )
            return {**_payment_read(existing), "key_id": self._public_key()}

        booking = await self.session.scalar(
            select(FlightBooking)
            .where(FlightBooking.id == booking_id, FlightBooking.user_id == user_id)
            .with_for_update()
        )
        kind = "flight"
        if booking is None:
            booking = await self.session.scalar(
                select(HotelBooking)
                .where(HotelBooking.id == booking_id, HotelBooking.user_id == user_id)
                .with_for_update()
            )
            kind = "hotel"
        if booking is None:
            raise AppError("Booking not found", code="booking_not_found", status_code=404)

        if booking.payment_status in {
            PaymentStatus.CAPTURED,
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }:
            raise AppError("Booking is already paid", code="booking_already_paid", status_code=409)

        # Phase 11 suppliers cannot consume a Razorpay payment: Duffel orders are unpaid holds,
        # while LiteAPI booking uses its own sandbox account-card method. No active workflow sets
        # this server-owned capability marker. This guard prevents collecting money until a
        # supplier settlement/capture/refund sequence is implemented end to end.
        capability = (booking.provider_metadata or {}).get("payment_authorization") or {}
        if (
            capability.get("provider") != "razorpay"
            or capability.get("state") != "awaiting_customer_payment"
        ):
            raise AppError(
                "Customer payment is not enabled for this booking because its supplier settlement "
                "flow is not integrated. No payment order was created.",
                code="supplier_payment_coordination_unavailable",
                status_code=409,
            )

        if kind == "flight":
            if booking.booking_status != FlightBookingStatus.CONFIRMED:
                raise AppError(
                    "Only supplier-confirmed bookings can enter payment",
                    code="booking_not_payable",
                    status_code=409,
                )
            flight_id, hotel_id = booking.id, None
        else:
            if booking.booking_status != HotelBookingStatus.CONFIRMED:
                raise AppError(
                    "Only supplier-confirmed bookings can enter payment",
                    code="booking_not_payable",
                    status_code=409,
                )
            flight_id, hotel_id = None, booking.id
        if booking.payment_status in {
            PaymentStatus.CAPTURED,
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }:
            raise AppError("Booking is already paid", code="booking_already_paid", status_code=409)
        if booking.currency.upper() != self.settings.razorpay_currency.upper():
            raise AppError(
                "Booking currency does not match the configured Razorpay currency",
                code="unsupported_currency",
                status_code=409,
            )

        minor = amount_to_minor(booking.total_amount, booking.currency)
        payment = Payment(
            user_id=user_id,
            flight_booking_id=flight_id,
            hotel_booking_id=hotel_id,
            provider="razorpay",
            amount=booking.total_amount,
            currency=booking.currency.upper(),
            payment_status=PaymentStatus.PENDING,
            idempotency_key=idempotency_key,
            provider_metadata={"request_state": "creating_order"},
        )
        self.session.add(payment)
        try:
            await self.session.flush()
            receipt = f"p_{payment.id.hex}"
            payment.provider_metadata = {"receipt": receipt, "request_state": "creating_order"}
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            existing = await self.session.scalar(
                select(Payment).where(
                    Payment.user_id == user_id, Payment.idempotency_key == idempotency_key
                )
            )
            if (
                existing is not None
                and (existing.flight_booking_id or existing.hotel_booking_id) == booking_id
            ):
                return {**_payment_read(existing), "key_id": self._public_key()}
            raise AppError(
                "Payment request conflicts with an existing request",
                code="idempotency_conflict",
                status_code=409,
            ) from None

        try:
            result = await self.providers.payments.create_order(
                amount=minor,
                currency=payment.currency,
                receipt=receipt,
                notes={"payment_id": str(payment.id), "booking_id": str(booking_id)},
            )
            payment.razorpay_order_id = result["id"]
            payment.provider_metadata = {
                "receipt": receipt,
                "order_status": result.get("status"),
                "amount_subunits": minor,
            }
            await self.session.commit()
        except (ProviderTimeout, ProviderOutcomeUnknown, ProviderError):
            await self.session.rollback()
            await self.session.refresh(payment)
            payment.reconciliation_required = True
            payment.provider_metadata = {
                **(payment.provider_metadata or {}),
                "request_state": "unknown",
            }
            await self.session.commit()
        await self.session.refresh(payment)
        return {**_payment_read(payment), "key_id": self._public_key()}

    def _public_key(self) -> str:
        return (
            self.settings.razorpay_key_id.get_secret_value()
            if self.settings.razorpay_key_id
            else ""
        )


class PaymentVerificationService:
    def __init__(
        self, session: AsyncSession, providers: ProviderRegistry, settings: Settings
    ) -> None:
        self.session, self.providers, self.settings = session, providers, settings

    async def verify(
        self,
        user_id: UUID,
        *,
        order_id: str,
        payment_id: str,
        signature: str,
    ) -> dict[str, Any]:
        payment = await self.session.scalar(
            select(Payment)
            .where(Payment.user_id == user_id, Payment.razorpay_order_id == order_id)
            .with_for_update()
        )
        if payment is None:
            raise AppError("Payment order not found", code="payment_not_found", status_code=404)
        secret = self.settings.razorpay_key_secret
        if secret is None or not RazorpayProvider.verify_checkout_signature(
            payment.razorpay_order_id or "", payment_id, signature, secret.get_secret_value()
        ):
            raise AppError(
                "Payment signature is invalid", code="invalid_payment_signature", status_code=400
            )
        if payment.verification_status == "verified" and payment.provider_payment_id == payment_id:
            return _payment_read(payment)
        if (
            payment.payment_status
            in {
                PaymentStatus.CAPTURED,
                PaymentStatus.PARTIALLY_REFUNDED,
                PaymentStatus.REFUNDED,
            }
            and payment.provider_payment_id != payment_id
        ):
            raise AppError(
                "This Razorpay order already has a successful payment",
                code="payment_already_settled",
                status_code=409,
            )

        try:
            details = await self.providers.payments.fetch_payment(payment_id)
        except ProviderError:
            await self.session.rollback()
            await self.session.refresh(payment)
            payment.reconciliation_required = True
            await self.session.commit()
            raise AppError(
                "Razorpay payment outcome is still unknown; reconcile before retrying",
                code="payment_reconciliation_required",
                status_code=504,
            ) from None
        if (
            details.get("order_id") != payment.razorpay_order_id
            or details.get("amount") != amount_to_minor(payment.amount, payment.currency)
            or details.get("currency") != payment.currency
        ):
            raise AppError(
                "Payment details do not match this order", code="payment_mismatch", status_code=409
            )
        status = details.get("status")
        target = {
            "authorized": PaymentStatus.AUTHORIZED,
            "captured": PaymentStatus.CAPTURED,
            "failed": PaymentStatus.FAILED,
        }.get(status)
        if target is None:
            raise AppError(
                "Razorpay has not reached a verifiable payment state",
                code="payment_pending",
                status_code=409,
            )
        payment.provider_payment_id = payment_id
        payment.verification_status = "verified"
        payment.reconciliation_required = False
        payment.provider_metadata = {
            **(payment.provider_metadata or {}),
            "method": details.get("method"),
            "captured": details.get("captured"),
        }
        await _set_payment_status(self.session, payment, target, source="checkout_verification")
        await self.session.commit()
        await self.session.refresh(payment)
        return _payment_read(payment)


class PaymentWebhookService:
    def __init__(self, session: AsyncSession, providers: ProviderRegistry, settings: Settings):
        self.session, self.providers, self.settings = session, providers, settings

    async def process(self, raw_body: bytes, *, signature: str | None, event_id: str | None):
        secret = self.settings.razorpay_webhook_secret
        if (
            not secret
            or not signature
            or not event_id
            or len(event_id) > 240
            or not RazorpayProvider.verify_webhook_signature(
                raw_body, signature, secret.get_secret_value()
            )
        ):
            raise AppError(
                "Webhook signature or event ID is invalid", code="invalid_webhook", status_code=400
            )
        try:
            body = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise AppError(
                "Webhook body is invalid JSON", code="invalid_webhook", status_code=400
            ) from None
        event_type = body.get("event") if isinstance(body, dict) else None
        if not isinstance(event_type, str) or len(event_type) > 80:
            raise AppError("Webhook event is invalid", code="invalid_webhook", status_code=400)

        event = await self.session.scalar(
            select(PaymentWebhookEvent)
            .where(
                PaymentWebhookEvent.provider == "razorpay", PaymentWebhookEvent.event_id == event_id
            )
            .with_for_update()
        )
        if event and event.processing_status in {"processed", "ignored", "mismatch"}:
            return {"accepted": True, "duplicate": True}
        if event is None:
            entity_type, entity = self._entity(event_type, body)
            event = PaymentWebhookEvent(
                provider="razorpay",
                event_id=event_id,
                event_type=event_type,
                subject_id=entity.get("id") if entity else None,
                processing_status="received",
            )
            self.session.add(event)
            try:
                await self.session.flush()
            except IntegrityError:
                await self.session.rollback()
                return {"accepted": True, "duplicate": True}
        entity_type, entity = self._entity(event_type, body)
        if entity is None:
            event.processing_status = "ignored"
            event.processed_at = datetime.now(UTC)
            await self.session.commit()
            return {"accepted": True, "duplicate": False}

        if event_type.startswith("payment.") and entity_type == "payment":
            if not entity.get("order_id") or not entity.get("id"):
                event.processing_status = "unmatched"
                await self.session.commit()
                return {"accepted": True, "duplicate": False, "matched": False}
            payment = await self.session.scalar(
                select(Payment)
                .where(
                    Payment.provider == "razorpay",
                    Payment.razorpay_order_id == entity.get("order_id"),
                )
                .with_for_update()
            )
            if payment is None:
                event.processing_status = "unmatched"
                await self.session.commit()
                return {"accepted": True, "duplicate": False, "matched": False}
            if (
                entity.get("amount") != amount_to_minor(payment.amount, payment.currency)
                or entity.get("currency") != payment.currency
            ):
                payment.reconciliation_required = True
                event.processing_status = "mismatch"
                event.processed_at = datetime.now(UTC)
                await self.session.commit()
                return {"accepted": True, "duplicate": False, "matched": True}
            state_map = {
                "payment.authorized": PaymentStatus.AUTHORIZED,
                "payment.captured": PaymentStatus.CAPTURED,
                "payment.failed": PaymentStatus.FAILED,
            }
            target = state_map.get(event_type)
            if target:
                settled_statuses = {
                    PaymentStatus.CAPTURED,
                    PaymentStatus.PARTIALLY_REFUNDED,
                    PaymentStatus.REFUNDED,
                }
                if (
                    payment.payment_status not in settled_statuses
                    or target == PaymentStatus.CAPTURED
                ):
                    payment.provider_payment_id = entity.get("id") or payment.provider_payment_id
                payment.verification_status = "verified"
                await _set_payment_status(self.session, payment, target, source="webhook")
            event.processing_status = "processed"
            event.processed_at = datetime.now(UTC)
            await self.session.commit()
            return {"accepted": True, "duplicate": False, "matched": True}

        if event_type == "refund.processed" and entity_type == "refund":
            refund = await self.session.scalar(
                select(PaymentRefund)
                .where(
                    PaymentRefund.provider == "razorpay",
                    PaymentRefund.provider_refund_id == entity.get("id"),
                )
                .with_for_update()
            )
            if refund is None and entity.get("payment_id") and entity.get("receipt"):
                refund = await self.session.scalar(
                    select(PaymentRefund)
                    .join(Payment, Payment.id == PaymentRefund.payment_id)
                    .where(
                        Payment.provider_payment_id == entity.get("payment_id"),
                        PaymentRefund.provider_metadata["receipt"].astext == entity.get("receipt"),
                    )
                    .with_for_update()
                )
            if refund is None:
                event.processing_status = "unmatched"
                await self.session.commit()
                return {"accepted": True, "duplicate": False, "matched": False}
            payment = await self.session.scalar(
                select(Payment).where(Payment.id == refund.payment_id).with_for_update()
            )
            refund.provider_refund_id = entity.get("id") or refund.provider_refund_id
            refund.status = "processed"
            refund.reconciliation_required = False
            if payment:
                await _recompute_refunded_status(self.session, payment)
            event.processing_status = "processed"
            event.processed_at = datetime.now(UTC)
            await self.session.commit()
            return {"accepted": True, "duplicate": False, "matched": True}

        event.processing_status = "ignored"
        event.processed_at = datetime.now(UTC)
        await self.session.commit()
        return {"accepted": True, "duplicate": False}

    @staticmethod
    def _entity(event_type: str, body: dict[str, Any]):
        if not isinstance(body, dict):
            return None, None
        key = "refund" if event_type.startswith("refund.") else "payment"
        entity = ((body.get("payload") or {}).get(key) or {}).get("entity")
        return key, entity if isinstance(entity, dict) else None


class PaymentReconciliationService:
    def __init__(self, session: AsyncSession, providers: ProviderRegistry):
        self.session, self.providers = session, providers

    async def reconcile(self, user_id: UUID, payment_id: UUID) -> dict[str, Any]:
        payment = await self.session.scalar(
            select(Payment)
            .where(Payment.id == payment_id, Payment.user_id == user_id)
            .with_for_update()
        )
        if payment is None:
            raise AppError("Payment not found", code="payment_not_found", status_code=404)
        if payment.provider_payment_id:
            details = await self.providers.payments.fetch_payment(payment.provider_payment_id)
            if (
                details.get("order_id") != payment.razorpay_order_id
                or details.get("amount") != amount_to_minor(payment.amount, payment.currency)
                or details.get("currency") != payment.currency
            ):
                payment.reconciliation_required = True
                await self.session.commit()
                return _payment_read(payment)
            target = {
                "authorized": PaymentStatus.AUTHORIZED,
                "captured": PaymentStatus.CAPTURED,
                "failed": PaymentStatus.FAILED,
            }.get(details.get("status"))
            if target is None:
                return _payment_read(payment)
            await _set_payment_status(
                self.session, payment, target, source="provider_reconciliation"
            )
            payment.reconciliation_required = False
            await self.session.commit()
            await self.session.refresh(payment)
            return _payment_read(payment)
        if payment.razorpay_order_id:
            attempts = await self.providers.payments.fetch_order_payments(payment.razorpay_order_id)
            matching = [
                item for item in attempts if item.get("order_id") == payment.razorpay_order_id
            ]
            settled = [
                item for item in matching if item.get("status") in {"authorized", "captured"}
            ]
            if len(settled) == 1:
                details = settled[0]
                if (
                    details.get("amount") != amount_to_minor(payment.amount, payment.currency)
                    or details.get("currency") != payment.currency
                ):
                    payment.reconciliation_required = True
                else:
                    payment.provider_payment_id = details.get("id")
                    target = PaymentStatus(details["status"])
                    await _set_payment_status(
                        self.session, payment, target, source="provider_reconciliation"
                    )
                    payment.reconciliation_required = False
            elif len(settled) > 1:
                payment.reconciliation_required = True
            await self.session.commit()
            await self.session.refresh(payment)
            return _payment_read(payment)
        raise AppError(
            "Razorpay order outcome is unknown and cannot be looked up by receipt. "
            "Manual reconciliation is required.",
            code="payment_manual_reconciliation_required",
            status_code=409,
        )

    async def reconcile_refund(
        self, user_id: UUID, payment_id: UUID, refund_id: UUID
    ) -> dict[str, Any]:
        refund = await self.session.scalar(
            select(PaymentRefund)
            .join(Payment, Payment.id == PaymentRefund.payment_id)
            .where(
                PaymentRefund.id == refund_id,
                PaymentRefund.payment_id == payment_id,
                Payment.user_id == user_id,
            )
            .with_for_update()
        )
        if refund is None:
            raise AppError("Refund not found", code="refund_not_found", status_code=404)
        if not refund.provider_refund_id:
            raise AppError(
                "Refund outcome has no provider reference; manual reconciliation is required",
                code="refund_manual_reconciliation_required",
                status_code=409,
            )
        details = await self.providers.payments.fetch_refund(refund.provider_refund_id)
        payment = await self.session.scalar(
            select(Payment).where(Payment.id == refund.payment_id).with_for_update()
        )
        if (
            payment is None
            or details.get("payment_id") != payment.provider_payment_id
            or details.get("amount") != amount_to_minor(refund.amount, refund.currency)
        ):
            refund.reconciliation_required = True
            await self.session.commit()
            return _refund_read(refund)
        state = details.get("status")
        if state not in {"pending", "processed", "failed"}:
            refund.reconciliation_required = True
        else:
            refund.status = state
            refund.reconciliation_required = False
            if state == "processed":
                await _recompute_refunded_status(self.session, payment)
        await self.session.commit()
        await self.session.refresh(refund)
        return _refund_read(refund)


class PaymentRefundService:
    def __init__(self, session: AsyncSession, providers: ProviderRegistry):
        self.session, self.providers = session, providers

    async def create(
        self, user_id: UUID, payment_id: UUID, *, amount: Decimal | None, idempotency_key: str
    ) -> dict[str, Any]:
        payment = await self.session.scalar(
            select(Payment)
            .where(Payment.id == payment_id, Payment.user_id == user_id)
            .with_for_update()
        )
        if payment is None:
            raise AppError("Payment not found", code="payment_not_found", status_code=404)
        existing = await self.session.scalar(
            select(PaymentRefund).where(
                PaymentRefund.payment_id == payment.id,
                PaymentRefund.idempotency_key == idempotency_key,
            )
        )
        requested = amount if amount is not None else payment.amount
        if existing:
            if existing.amount != requested:
                raise AppError(
                    "Idempotency key was used for a different refund amount",
                    code="idempotency_conflict",
                    status_code=409,
                )
            return _refund_read(existing)
        if payment.provider != "razorpay" or payment.payment_status not in {
            PaymentStatus.CAPTURED,
            PaymentStatus.PARTIALLY_REFUNDED,
        }:
            raise AppError(
                "Only captured Razorpay payments can be refunded",
                code="payment_not_refundable",
                status_code=409,
            )
        if not payment.provider_payment_id:
            raise AppError(
                "Captured payment reference is missing",
                code="payment_not_refundable",
                status_code=409,
            )
        amount_minor = amount_to_minor(requested, payment.currency)
        already_reserved = await self.session.scalar(
            select(func.coalesce(func.sum(PaymentRefund.amount), 0)).where(
                PaymentRefund.payment_id == payment.id,
                PaymentRefund.status != "failed",
            )
        )
        if requested + already_reserved > payment.amount:
            raise AppError(
                "Refund amount exceeds the unrefunded balance",
                code="refund_amount_exceeded",
                status_code=409,
            )
        refund = PaymentRefund(
            payment_id=payment.id,
            provider="razorpay",
            idempotency_key=idempotency_key,
            amount=requested,
            currency=payment.currency,
            status="pending",
        )
        self.session.add(refund)
        try:
            await self.session.flush()
            receipt = f"r_{refund.id.hex}"
            refund.provider_metadata = {"receipt": receipt}
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            existing = await self.session.scalar(
                select(PaymentRefund).where(
                    PaymentRefund.payment_id == payment_id,
                    PaymentRefund.idempotency_key == idempotency_key,
                )
            )
            if existing:
                return _refund_read(existing)
            raise
        try:
            result = await self.providers.payments.create_refund(
                payment_id=payment.provider_payment_id or "", amount=amount_minor, receipt=receipt
            )
            refund.provider_refund_id = result["id"]
            payment.refund_reference = result["id"]
            refund.status = "processed" if result.get("status") == "processed" else "pending"
            if refund.status == "processed":
                await _recompute_refunded_status(self.session, payment)
            await self.session.commit()
        except ProviderResponseError:
            await self.session.rollback()
            await self.session.refresh(refund)
            refund.status = "failed"
            await self.session.commit()
        except (ProviderTimeout, ProviderOutcomeUnknown, ProviderError):
            await self.session.rollback()
            await self.session.refresh(refund)
            refund.reconciliation_required = True
            refund.provider_metadata = {**(refund.provider_metadata or {}), "outcome": "unknown"}
            await self.session.commit()
        await self.session.refresh(refund)
        return _refund_read(refund)
