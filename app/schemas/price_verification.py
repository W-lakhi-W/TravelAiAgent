"""Public request and response schemas for supplier price revalidation."""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PriceVerificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    verification_id: UUID = Field(validation_alias="id")
    offer_id: UUID
    provider: str
    offer_type: Literal["flight", "hotel"]
    verification_status: str = Field(validation_alias="status")
    original_price: Decimal
    original_currency: str
    verified_price: Decimal | None
    currency: str | None = Field(validation_alias="verified_currency")
    price_difference: Decimal | None
    price_difference_percentage: Decimal | None = Field(validation_alias="percentage_difference")
    original_expiry: datetime | None
    verified_at: datetime
    new_expiry: datetime | None
    availability_status: str
    conditions_changed: bool
    price_changed: bool
    requires_user_approval: bool
    provider_reference: str | None
    provider_details: dict[str, object]
    warnings: list[str]
    failure_reason: str | None
    approval_status: str
    approved_at: datetime | None


class PriceApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verified_price: Decimal = Field(ge=0)
    currency: str = Field(pattern=r"^[A-Za-z]{3}$")
