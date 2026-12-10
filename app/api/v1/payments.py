"""Authenticated payment operations and Razorpay's signed webhook receiver."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.core.exceptions import AppError
from app.db.database import get_db_session
from app.db.models import Payment, User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.schemas.payments import (
    PaymentOrderCreate,
    PaymentRefundCreate,
    PaymentVerificationRequest,
)
from app.services.payments import (
    PaymentReconciliationService,
    PaymentRefundService,
    PaymentService,
    PaymentVerificationService,
    PaymentWebhookService,
    _payment_read,
)

router = APIRouter(tags=["payments"])
IdempotencyHeader = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=160)]


def _require_provider(settings: Settings) -> None:
    if settings.payment_provider != "razorpay":
        raise AppError(
            "Razorpay is not configured", code="payment_provider_unavailable", status_code=503
        )


@router.post("/payments/orders")
async def create_payment_order(
    body: PaymentOrderCreate,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key: IdempotencyHeader,
):
    _require_provider(settings)
    return await PaymentService(session, providers, settings).create_order(
        user.id, body.booking_id, idempotency_key
    )


@router.post("/payments/verify")
async def verify_payment(
    body: PaymentVerificationRequest,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    _require_provider(settings)
    return await PaymentVerificationService(session, providers, settings).verify(
        user.id,
        order_id=body.razorpay_order_id,
        payment_id=body.razorpay_payment_id,
        signature=body.razorpay_signature,
    )


@router.post("/payments/webhooks/razorpay")
async def razorpay_webhook(
    request: Request,
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    signature: Annotated[str | None, Header(alias="X-Razorpay-Signature")] = None,
    event_id: Annotated[str | None, Header(alias="x-razorpay-event-id")] = None,
):
    _require_provider(settings)
    body = await request.body()
    if len(body) > 1_000_000:
        raise AppError("Webhook payload is too large", code="invalid_webhook", status_code=413)
    return await PaymentWebhookService(session, providers, settings).process(
        body, signature=signature, event_id=event_id
    )


@router.get("/payments/{payment_id}")
async def get_payment(
    payment_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    payment = await session.scalar(
        select(Payment).where(Payment.id == payment_id, Payment.user_id == user.id)
    )
    if payment is None:
        raise AppError("Payment not found", code="payment_not_found", status_code=404)
    return _payment_read(payment)


@router.post("/payments/{payment_id}/refund")
async def create_refund(
    payment_id: UUID,
    body: PaymentRefundCreate,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key: IdempotencyHeader,
):
    _require_provider(settings)
    return await PaymentRefundService(session, providers).create(
        user.id, payment_id, amount=body.amount, idempotency_key=idempotency_key
    )


@router.post("/payments/{payment_id}/reconcile")
async def reconcile_payment(
    payment_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    _require_provider(settings)
    return await PaymentReconciliationService(session, providers).reconcile(user.id, payment_id)


@router.post("/payments/{payment_id}/refunds/{refund_id}/reconcile")
async def reconcile_refund(
    payment_id: UUID,
    refund_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    _require_provider(settings)
    return await PaymentReconciliationService(session, providers).reconcile_refund(
        user.id, payment_id, refund_id
    )
