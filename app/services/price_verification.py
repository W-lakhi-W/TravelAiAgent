"""Owned-offer verification, exact-price comparison, and explicit approvals."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import FlightOffer as StoredFlightOffer
from app.db.models import HotelOffer as StoredHotelOffer
from app.db.models import PriceVerification, PriceVerificationStatus
from app.providers.errors import ProviderError, ProviderNotFoundError, ProviderOfferExpired
from app.providers.registry import ProviderRegistry


class VerificationConflict(Exception):
    """A stale or state-invalid verification/approval request."""


class _ChangedItinerary(Exception):
    """The supplier returned segments inconsistent with the stored search result."""


class PriceComparisonService:
    @staticmethod
    def compare(original: Decimal, original_currency: str, current: Decimal, current_currency: str):
        if original_currency != current_currency:
            raise ValueError("Price currencies differ; conversion is not supported")
        difference = current - original
        percentage = difference / original * Decimal(100) if original else None
        return difference, percentage, difference != 0


def _itinerary_identity(segments: list[dict[str, Any]]) -> list[tuple[Any, Any]]:
    return [
        (
            item.get("departure_airport_code"),
            item.get("arrival_airport_code"),
            item.get("flight_number"),
        )
        for item in segments
    ]


def _verification_json(row: PriceVerification) -> dict[str, Any]:
    return {
        "verification_id": row.id,
        "offer_id": row.flight_offer_id or row.hotel_offer_id,
        "provider": row.provider,
        "offer_type": row.offer_type,
        "verification_status": row.status.value,
        "original_price": row.original_price,
        "original_currency": row.original_currency,
        "verified_price": row.verified_price,
        "currency": row.verified_currency,
        "price_difference": row.price_difference,
        "price_difference_percentage": row.percentage_difference,
        "original_expiry": row.original_expiry,
        "verified_at": row.verified_at,
        "new_expiry": row.new_expiry,
        "availability_status": row.availability_status,
        "conditions_changed": row.conditions_changed,
        "price_changed": row.price_difference not in (None, Decimal(0)),
        "requires_user_approval": row.approval_status == "required",
        "provider_reference": row.provider_reference,
        "provider_details": row.provider_details,
        "warnings": row.warnings,
        "failure_reason": row.failure_reason,
        "approval_status": row.approval_status,
        "approved_at": row.approved_at,
    }


class _VerificationService:
    offer_type: Literal["flight", "hotel"]
    model: Any

    def __init__(self, session: AsyncSession, providers: ProviderRegistry) -> None:
        self.session, self.providers = session, providers

    async def verify(self, user_id: UUID, offer_id: UUID) -> dict[str, Any]:
        offer = await self.session.scalar(
            select(self.model)
            .where(self.model.id == offer_id, self.model.user_id == user_id)
            .with_for_update()
        )
        if offer is None:
            raise LookupError("Offer not found")
        now = datetime.now(UTC)
        offer_filter = (
            PriceVerification.flight_offer_id == offer.id
            if self.offer_type == "flight"
            else PriceVerification.hotel_offer_id == offer.id
        )
        previous = await self.session.scalar(
            select(PriceVerification)
            .where(
                PriceVerification.user_id == user_id,
                offer_filter,
                PriceVerification.superseded.is_(False),
            )
            .order_by(PriceVerification.created_at.desc())
            .limit(1)
        )
        if previous is not None and previous.valid_until > now:
            return _verification_json(previous)
        row = PriceVerification(
            user_id=user_id,
            flight_offer_id=offer.id if self.offer_type == "flight" else None,
            hotel_offer_id=offer.id if self.offer_type == "hotel" else None,
            provider=offer.provider,
            offer_type=self.offer_type,
            status=PriceVerificationStatus.FAILED,
            original_price=offer.price,
            original_currency=offer.currency,
            verified_at=now,
            valid_until=now,
            original_expiry=offer.expires_at,
            availability_status="unknown",
            warnings=[],
            failure_reason=None,
            approval_status="not_required",
        )
        try:
            if self.offer_type == "flight":
                refreshed = await self.providers.flights.get_offer(offer.provider_offer_id)
                price, currency, expiry = refreshed.price, refreshed.currency, refreshed.expires_at
                ref, warnings = refreshed.offer_id, []
            else:
                refreshed = await self.providers.hotels.prebook_rate(offer.provider_offer_id)
                price, currency, expiry = (
                    refreshed["price"],
                    refreshed["currency"],
                    refreshed["expires_at"],
                )
                ref = refreshed["prebook_id"]
                row.provider_details = {
                    "prebook_id": ref,
                    "cancellation_conditions": refreshed.get("conditions"),
                    "refundable": refreshed.get("refundable"),
                    "payment_types": refreshed.get("payment_types", []),
                    "sandbox": refreshed.get("sandbox"),
                    "hotel_id": offer.provider_metadata.get("hotel_id"),
                    "room_id": offer.provider_metadata.get("room_id"),
                    "mapped_room_id": offer.provider_metadata.get("mapped_room_id"),
                    "check_in": offer.check_in.isoformat(),
                    "check_out": offer.check_out.isoformat(),
                    "room_count": offer.room_count,
                    "guest_count": offer.guest_count,
                }
                warnings = [
                    "LiteAPI rate prebook created; this is not a confirmed reservation or payment."
                ]
                original_rate = offer.provider_metadata.get("original_rate", {})
                original_conditions = original_rate.get("cancellation_policies")
                original_refundable = original_rate.get("refundable")
                row.conditions_changed = (
                    refreshed.get("conditions") is not None
                    and refreshed.get("conditions") != original_conditions
                ) or (
                    refreshed.get("refundable") is not None
                    and refreshed.get("refundable") != original_refundable
                )
                if row.conditions_changed:
                    warnings.append(
                        "Updated cancellation or refund conditions were returned by the supplier."
                    )
            if isinstance(expiry, str):
                expiry = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
            if expiry is not None and expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=UTC)
            if self.offer_type == "flight":
                old_segments = offer.provider_metadata.get("segments", [])
                new_segments = [segment.model_dump(mode="json") for segment in refreshed.segments]
                if _itinerary_identity(old_segments) != _itinerary_identity(new_segments):
                    row.status = PriceVerificationStatus.FAILED
                    row.availability_status = "changed"
                    row.failure_reason = "Supplier returned a different itinerary identity."
                    row.provider_details = {"itinerary_changed": True}
                    raise _ChangedItinerary
                row.provider_details = {
                    "segments": new_segments,
                    "baggage_allowance": refreshed.baggage_allowance,
                    "available_services": refreshed.fare_conditions.get("available_services", []),
                    "payment_requirements": refreshed.payment_requirements,
                }
            row.verified_price, row.verified_currency = price, currency
            row.new_expiry, row.provider_reference, row.warnings = expiry, ref, warnings
            row.availability_status = "available"
            if expiry is not None and expiry <= now:
                row.status, row.availability_status = PriceVerificationStatus.EXPIRED, "expired"
            elif currency != offer.currency:
                row.status = PriceVerificationStatus.FAILED
                row.failure_reason = (
                    "Supplier returned a different currency; conversion is unavailable."
                )
            else:
                diff, percent, changed = PriceComparisonService.compare(
                    offer.price, offer.currency, price, currency
                )
                row.price_difference, row.percentage_difference = diff, percent
                row.status = (
                    PriceVerificationStatus.PRICE_CHANGED
                    if changed
                    else PriceVerificationStatus.VERIFIED
                )
                row.approval_status = (
                    "required" if changed or row.conditions_changed else "not_required"
                )
            row.valid_until = (
                min(expiry, now + timedelta(minutes=5)) if expiry else now + timedelta(minutes=5)
            )
        except ProviderNotFoundError:
            row.status, row.availability_status = PriceVerificationStatus.UNAVAILABLE, "unavailable"
            row.failure_reason = "Supplier no longer has this offer."
        except ProviderOfferExpired:
            row.status, row.availability_status = PriceVerificationStatus.EXPIRED, "expired"
            row.failure_reason = "Supplier reports that this offer expired or became outdated."
        except _ChangedItinerary:
            pass
        except (ProviderError, ValueError, KeyError, TypeError):
            row.status = PriceVerificationStatus.FAILED
            row.failure_reason = "Supplier verification could not be completed."
        if row.valid_until <= now:
            # A repeated request within this short window returns the audited result. This is
            # especially important when LiteAPI's non-idempotent prebook outcome is uncertain.
            row.valid_until = now + timedelta(minutes=5)
        await self.session.execute(
            update(PriceVerification)
            .where(
                PriceVerification.user_id == user_id,
                offer_filter,
                PriceVerification.superseded.is_(False),
            )
            .values(superseded=True)
        )
        self.session.add(row)
        await self.session.commit()
        await self.session.refresh(row)
        return _verification_json(row)


class FlightPriceVerificationService(_VerificationService):
    offer_type = "flight"
    model = StoredFlightOffer


class HotelPriceVerificationService(_VerificationService):
    offer_type = "hotel"
    model = StoredHotelOffer


class OfferApprovalService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def approve(self, user_id: UUID, verification_id: UUID, price: Decimal, currency: str):
        row = await self.session.scalar(
            select(PriceVerification)
            .where(PriceVerification.id == verification_id, PriceVerification.user_id == user_id)
            .with_for_update()
        )
        if row is None:
            raise LookupError("Verification not found")
        if (
            row.superseded
            or row.status
            not in (PriceVerificationStatus.PRICE_CHANGED, PriceVerificationStatus.VERIFIED)
            or row.approval_status != "required"
            or row.valid_until <= datetime.now(UTC)
            or row.verified_price != price
            or row.verified_currency != currency.upper()
        ):
            raise VerificationConflict(
                "Verification is stale or the submitted price does not match"
            )
        approved_at = datetime.now(UTC)
        changed = await self.session.execute(
            update(PriceVerification)
            .where(
                PriceVerification.id == verification_id,
                PriceVerification.user_id == user_id,
                PriceVerification.status.in_(
                    [PriceVerificationStatus.PRICE_CHANGED, PriceVerificationStatus.VERIFIED]
                ),
                PriceVerification.approval_status == "required",
                PriceVerification.superseded.is_(False),
                PriceVerification.valid_until > approved_at,
                PriceVerification.verified_price == price,
                PriceVerification.verified_currency == currency.upper(),
            )
            .values(
                approval_status="approved",
                approved_at=approved_at,
                approved_price=row.verified_price,
                approved_currency=row.verified_currency,
            )
        )
        if changed.rowcount != 1:
            await self.session.rollback()
            raise VerificationConflict("Verification was approved or changed concurrently")
        await self.session.refresh(row)
        await self.session.commit()
        await self.session.refresh(row)
        return _verification_json(row)


async def get_verification(session: AsyncSession, user_id: UUID, verification_id: UUID):
    row = await session.scalar(
        select(PriceVerification).where(
            PriceVerification.id == verification_id, PriceVerification.user_id == user_id
        )
    )
    if row is None:
        raise LookupError("Verification not found")
    return _verification_json(row)
