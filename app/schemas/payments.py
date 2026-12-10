"""Authenticated payment API request and response contracts."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PaymentOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    booking_id: UUID


class PaymentVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    razorpay_order_id: str = Field(min_length=1, max_length=240)
    razorpay_payment_id: str = Field(min_length=1, max_length=240)
    razorpay_signature: str = Field(pattern=r"^[a-fA-F0-9]{64}$", max_length=64)


class PaymentRefundCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)


class PaymentRead(BaseModel):
    payment_id: UUID
    booking_id: UUID
    provider: str
    provider_order_id: str | None
    provider_payment_id: str | None
    amount: Decimal
    currency: str
    payment_status: str
    verification_status: str
    reconciliation_required: bool
    created_at: datetime
    completed_at: datetime | None
    refund_reference: str | None
    provider_details: dict[str, Any] = Field(default_factory=dict)


class PaymentRefundRead(BaseModel):
    refund_id: UUID
    payment_id: UUID
    provider_refund_id: str | None
    amount: Decimal
    currency: str
    status: str
    reconciliation_required: bool
