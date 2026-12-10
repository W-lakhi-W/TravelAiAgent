"""Idempotent, owner-checked booking execution and supplier outcome recording."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.db.models import (
    BookingStatusHistory,
    FlightBooking,
    FlightBookingStatus,
    FlightOffer,
    HotelBooking,
    HotelBookingStatus,
    HotelGuest,
    HotelOffer,
    Passenger,
    PaymentStatus,
    PriceVerification,
    PriceVerificationStatus,
    User,
)
from app.providers.errors import (
    ProviderError,
    ProviderNotFoundError,
    ProviderOutcomeUnknown,
    ProviderResponseError,
    ProviderTimeout,
)
from app.providers.registry import ProviderRegistry
from app.schemas.bookings import FlightBookingCreate, HotelBookingCreate
from app.services.booking_workflows import FLIGHT_TRANSITIONS, HOTEL_TRANSITIONS, InvalidTransition


def _fingerprint(values: dict[str, Any]) -> str:
    packed = json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(packed.encode()).hexdigest()


def _verification_ok(
    verification: PriceVerification | None,
    *,
    user_id: UUID,
    offer_id: UUID,
    price: Decimal,
    currency: str,
) -> None:
    if verification is None:
        raise AppError(
            "Price verification not found", code="verification_not_found", status_code=404
        )
    if (
        verification.superseded
        or verification.valid_until <= datetime.now(UTC)
        or verification.status
        not in (PriceVerificationStatus.VERIFIED, PriceVerificationStatus.PRICE_CHANGED)
        or (verification.flight_offer_id or verification.hotel_offer_id) != offer_id
        or verification.verified_price != price
        or verification.verified_currency != currency.upper()
    ):
        raise AppError(
            "Price verification is stale or does not match",
            code="stale_verification",
            status_code=409,
        )
    if verification.approval_status == "required":
        raise AppError(
            "Explicit approval of the exact verified price and conditions is required",
            code="approval_required",
            status_code=409,
        )
    if verification.approval_status not in {"approved", "not_required"}:
        raise AppError(
            "Verification is not approved for booking", code="approval_required", status_code=409
        )


def _history(booking: FlightBooking | HotelBooking, next_status: str, reason: str | None = None):
    old = booking.booking_status.value
    if isinstance(booking, FlightBooking):
        target = FlightBookingStatus(next_status)
        if target not in FLIGHT_TRANSITIONS[booking.booking_status]:
            raise InvalidTransition("Invalid flight booking status transition")
    else:
        target = HotelBookingStatus(next_status)
        if target not in HOTEL_TRANSITIONS[booking.booking_status]:
            raise InvalidTransition("Invalid hotel booking status transition")
    booking.booking_status = target
    return BookingStatusHistory(
        flight_booking_id=booking.id if isinstance(booking, FlightBooking) else None,
        hotel_booking_id=booking.id if isinstance(booking, HotelBooking) else None,
        previous_status=old,
        new_status=next_status,
        reason=reason,
    )


def booking_read(booking: FlightBooking | HotelBooking, kind: str) -> dict[str, Any]:
    return {
        "booking_id": booking.id,
        "booking_type": kind,
        "provider": booking.provider,
        "provider_booking_id": booking.provider_booking_id,
        "booking_reference": booking.booking_reference,
        "booking_status": booking.booking_status.value,
        "workflow_status": "reconciliation_required"
        if booking.reconciliation_required
        else booking.booking_status.value,
        "payment_status": booking.payment_status.value,
        "cancellation_status": booking.cancellation_status,
        "reconciliation_required": booking.reconciliation_required,
        "amount": booking.total_amount,
        "currency": booking.currency,
        "verification_id": booking.verification_id,
        "created_at": booking.created_at,
        "updated_at": booking.updated_at,
        "failure_reason": booking.failure_reason,
        "provider_details": booking.provider_metadata,
    }


class _BookingService:
    def __init__(self, session: AsyncSession, providers: ProviderRegistry) -> None:
        self.session = session
        self.providers = providers

    async def _verification(self, user_id: UUID, verification_id: UUID):
        return await self.session.scalar(
            select(PriceVerification)
            .where(PriceVerification.id == verification_id, PriceVerification.user_id == user_id)
            .with_for_update()
        )

    async def _duplicate(self, model: Any, user_id: UUID, key: str, fingerprint: str):
        found = await self.session.scalar(
            select(model).where(model.user_id == user_id, model.idempotency_key == key)
        )
        if found is None:
            return None
        if found.request_fingerprint != fingerprint:
            raise AppError(
                "Idempotency key was already used for a different request",
                code="idempotency_conflict",
                status_code=409,
            )
        return found


class FlightBookingService(_BookingService):
    async def create(
        self, *, user: User, request: FlightBookingCreate, idempotency_key: str
    ) -> dict[str, Any]:
        fingerprint = _fingerprint(request.model_dump(mode="json"))
        existing = await self._duplicate(FlightBooking, user.id, idempotency_key, fingerprint)
        if existing is not None:
            return booking_read(existing, "flight")
        offer = await self.session.scalar(
            select(FlightOffer)
            .where(FlightOffer.id == request.offer_id, FlightOffer.user_id == user.id)
            .with_for_update()
        )
        if offer is None:
            raise AppError("Flight offer not found", code="offer_not_found", status_code=404)
        verification = await self._verification(user.id, request.verification_id)
        _verification_ok(
            verification,
            user_id=user.id,
            offer_id=offer.id,
            price=request.verified_price,
            currency=request.currency,
        )
        if offer.provider != "duffel":
            raise AppError(
                "Only verified Duffel offers can be booked",
                code="provider_not_bookable",
                status_code=409,
            )
        provider_details = verification.provider_details or {}
        requirements = provider_details.get("payment_requirements") or {}
        payment_deadline = requirements.get("payment_required_by")
        if requirements.get("requires_instant_payment") is not False:
            raise AppError(
                "Duffel requires payment, but no supported payment intent is available. "
                "No order was created.",
                code="payment_prerequisite_missing",
                status_code=409,
            )
        if payment_deadline:
            deadline = datetime.fromisoformat(str(payment_deadline).replace("Z", "+00:00"))
            if deadline <= datetime.now(UTC):
                raise AppError(
                    "Duffel hold payment deadline has passed", code="offer_expired", status_code=409
                )
        profiles = list(
            await self.session.scalars(
                select(Passenger).where(
                    Passenger.id.in_(request.passenger_ids),
                    Passenger.user_id == user.id,
                    Passenger.flight_booking_id.is_(None),
                )
            )
        )
        if len(profiles) != len(set(request.passenger_ids)):
            raise AppError(
                "One or more passenger profiles are unavailable",
                code="passenger_not_found",
                status_code=404,
            )
        search = (offer.provider_metadata or {}).get("search", {})
        expected_types = {
            "adult": int(search.get("adults", 0)),
            "child": int(search.get("children", 0)),
            "infant": int(search.get("infants", 0)),
        }
        actual_types = {
            passenger_type: sum(
                profile.passenger_type.value == passenger_type for profile in profiles
            )
            for passenger_type in expected_types
        }
        if any(expected_types.values()) and actual_types != expected_types:
            raise AppError(
                "Passenger count must match the selected offer", code="passenger_count_mismatch"
            )
        for passenger in profiles:
            years = (date.today() - passenger.date_of_birth).days // 365
            if (
                passenger.passenger_type.value == "adult"
                and years < 12
                or passenger.passenger_type.value == "child"
                and not 2 <= years < 12
                or passenger.passenger_type.value == "infant"
                and years >= 2
            ):
                raise AppError(
                    "Passenger age does not match the passenger type",
                    code="passenger_type_mismatch",
                )
        passengers = []
        for passenger in profiles:
            if not all(
                (
                    passenger.date_of_birth,
                    passenger.title,
                    passenger.gender,
                    passenger.email,
                    passenger.phone_number,
                )
            ):
                raise AppError(
                    "Passenger profile is missing date of birth, title, gender, email, or phone",
                    code="passenger_details_missing",
                )
            passengers.append(
                {
                    "given_name": passenger.first_name,
                    "family_name": passenger.last_name,
                    "born_on": passenger.date_of_birth.isoformat(),
                    "title": passenger.title,
                    "gender": passenger.gender,
                    "email": passenger.email,
                    "phone_number": passenger.phone_number,
                }
            )
        booking = FlightBooking(
            user_id=user.id,
            trip_id=offer.trip_id,
            provider="duffel",
            offer_id=offer.id,
            booking_status=FlightBookingStatus.PENDING,
            total_amount=request.verified_price,
            currency=request.currency.upper(),
            payment_status=PaymentStatus.PENDING,
            idempotency_key=idempotency_key,
            verification_id=verification.id,
            request_fingerprint=fingerprint,
            reconciliation_required=True,
            provider_metadata={"local_request_id": str(UUID(int=0))},
        )
        self.session.add(booking)
        try:
            await self.session.flush()
            booking.provider_metadata = {"local_request_id": str(booking.id)}
            self.session.add(_history(booking, FlightBookingStatus.BOOKING_IN_PROGRESS.value))
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            duplicate = await self._duplicate(FlightBooking, user.id, idempotency_key, fingerprint)
            if duplicate is not None:
                return booking_read(duplicate, "flight")
            raise
        provider = self.providers.flights
        try:
            result = await provider.create_order(
                {
                    "selected_offers": [offer.provider_offer_id],
                    "passengers": passengers,
                    "type": "hold",
                    "metadata": {"local_booking_id": str(booking.id)},
                }
            )
            await self.session.refresh(booking)
            booking.provider_booking_id = result.get("id")
            booking.booking_reference = result.get("booking_reference")
            booking.provider_metadata = {
                "live_mode": result.get("live_mode"),
                "payment_status": result.get("payment_status"),
                "available_actions": result.get("available_actions", []),
            }
            if result.get("live_mode") is not False or not result.get("id"):
                booking.reconciliation_required = True
                booking.failure_reason = "Supplier response needs reconciliation."
            else:
                booking.reconciliation_required = False
                self.session.add(_history(booking, FlightBookingStatus.PAYMENT_PENDING.value))
                for profile in profiles:
                    self.session.add(
                        Passenger(
                            user_id=user.id,
                            flight_booking_id=booking.id,
                            first_name=profile.first_name,
                            last_name=profile.last_name,
                            date_of_birth=profile.date_of_birth,
                            passenger_type=profile.passenger_type,
                            passport_country=profile.passport_country,
                            title=profile.title,
                            gender=profile.gender,
                            email=profile.email,
                            phone_number=profile.phone_number,
                        )
                    )
            await self.session.commit()
            await self.session.refresh(booking)
        except (ProviderTimeout, ProviderOutcomeUnknown):
            await self._uncertain(
                booking, "Duffel order outcome is unknown; reconcile before retrying."
            )
        except (ProviderResponseError, ProviderNotFoundError):
            await self._failed(booking, "Duffel rejected the order request.")
        except ProviderError:
            await self._uncertain(
                booking, "Duffel order outcome is unknown; reconcile before retrying."
            )
        return booking_read(booking, "flight")

    async def _uncertain(self, booking: FlightBooking, reason: str) -> None:
        await self.session.rollback()
        await self.session.refresh(booking)
        booking.reconciliation_required = True
        booking.failure_reason = reason
        booking.provider_metadata = {
            **(booking.provider_metadata or {}),
            "reconciliation": "manual",
        }
        self.session.add(
            BookingStatusHistory(
                flight_booking_id=booking.id,
                previous_status=booking.booking_status.value,
                new_status="reconciliation_required",
                reason="Supplier request outcome is uncertain.",
            )
        )
        await self.session.commit()
        await self.session.refresh(booking)

    async def _failed(self, booking: FlightBooking, reason: str) -> None:
        await self.session.rollback()
        await self.session.refresh(booking)
        booking.reconciliation_required = False
        booking.failure_reason = reason
        self.session.add(_history(booking, FlightBookingStatus.FAILED.value, reason))
        await self.session.commit()
        await self.session.refresh(booking)


class HotelBookingService(_BookingService):
    def __init__(
        self, session: AsyncSession, providers: ProviderRegistry, settings: Settings
    ) -> None:
        super().__init__(session, providers)
        self.settings = settings

    async def create(
        self, *, user: User, request: HotelBookingCreate, idempotency_key: str
    ) -> dict[str, Any]:
        if (
            not self.settings.liteapi_sandbox_booking_enabled
            or self.settings.liteapi_source_mode != "sandbox"
        ):
            raise AppError(
                "LiteAPI booking is disabled. Enable the explicit sandbox booking setting "
                "to test bookings.",
                code="booking_disabled",
                status_code=409,
            )
        fingerprint = _fingerprint(request.model_dump(mode="json"))
        existing = await self._duplicate(HotelBooking, user.id, idempotency_key, fingerprint)
        if existing is not None:
            return booking_read(existing, "hotel")
        offer = await self.session.scalar(
            select(HotelOffer)
            .where(HotelOffer.id == request.offer_id, HotelOffer.user_id == user.id)
            .with_for_update()
        )
        if offer is None:
            raise AppError("Hotel offer not found", code="offer_not_found", status_code=404)
        verification = await self._verification(user.id, request.verification_id)
        _verification_ok(
            verification,
            user_id=user.id,
            offer_id=offer.id,
            price=request.verified_price,
            currency=request.currency,
        )
        if offer.provider != "liteapi" or verification.provider_reference is None:
            raise AppError(
                "A current LiteAPI prebook reference is required",
                code="prebook_missing",
                status_code=409,
            )
        if verification.provider_details.get("sandbox") is not True:
            raise AppError(
                "Supplier did not confirm this prebook is sandbox data. No booking was sent.",
                code="sandbox_not_confirmed",
                status_code=409,
            )
        if "ACC_CREDIT_CARD" not in verification.provider_details.get("payment_types", []):
            raise AppError(
                "The supplier did not return the sandbox account-card payment method. "
                "No booking was sent.",
                code="payment_prerequisite_missing",
                status_code=409,
            )
        if len(request.guests) != offer.guest_count:
            raise AppError(
                "Guest count must match the selected hotel rate", code="guest_count_mismatch"
            )
        if {guest.occupancy_number for guest in request.guests} - set(
            range(1, offer.room_count + 1)
        ):
            raise AppError(
                "Guest occupancy numbers must match the selected rooms", code="invalid_occupancy"
            )
        search = offer.provider_metadata.get("search", {})
        occupancies = search.get("occupancies", [])
        if occupancies:
            expected = {
                index: int(room.get("adults", 0)) + len(room.get("children", []))
                for index, room in enumerate(occupancies, start=1)
            }
            actual = {
                index: sum(guest.occupancy_number == index for guest in request.guests)
                for index in range(1, offer.room_count + 1)
            }
            if expected != actual:
                raise AppError(
                    "Guest assignment must match each room's original occupancy",
                    code="occupancy_mismatch",
                )
        holder_names = user.full_name.strip().split(maxsplit=1)
        if len(holder_names) != 2:
            raise AppError(
                "Account holder must have a first and last name before booking",
                code="holder_details_missing",
            )
        booking = HotelBooking(
            user_id=user.id,
            trip_id=offer.trip_id,
            provider="liteapi",
            offer_id=offer.id,
            booking_status=HotelBookingStatus.PENDING,
            total_amount=request.verified_price,
            currency=request.currency.upper(),
            payment_status=PaymentStatus.PENDING,
            idempotency_key=idempotency_key,
            verification_id=verification.id,
            request_fingerprint=fingerprint,
            reconciliation_required=True,
            provider_metadata={
                "local_request_id": str(UUID(int=0)),
                "prebook_id": verification.provider_reference,
            },
        )
        self.session.add(booking)
        try:
            await self.session.flush()
            booking.provider_metadata = {
                "local_request_id": str(booking.id),
                "prebook_id": verification.provider_reference,
            }
            self.session.add(_history(booking, HotelBookingStatus.BOOKING_IN_PROGRESS.value))
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            duplicate = await self._duplicate(HotelBooking, user.id, idempotency_key, fingerprint)
            if duplicate is not None:
                return booking_read(duplicate, "hotel")
            raise
        provider = self.providers.hotels
        try:
            result = await provider.book_rate(
                prebook_id=verification.provider_reference,
                client_reference=str(booking.id),
                holder={
                    "firstName": holder_names[0],
                    "lastName": holder_names[1],
                    "email": user.email,
                },
                guests=[guest.model_dump(by_alias=False) for guest in request.guests],
            )
            await self.session.refresh(booking)
            booking.provider_booking_id = result.get("bookingId")
            booking.booking_reference = result.get("hotelConfirmationCode")
            booking.provider_metadata = {
                "status": result.get("status"),
                "payment_status": result.get("paymentStatus"),
                "sandbox": result.get("sandbox"),
                "cancellation_policies": result.get("cancellationPolicies"),
                "booked_rooms": result.get("bookedRooms"),
            }
            if (
                result.get("status") == "CONFIRMED"
                and result.get("bookingId")
                and result.get("sandbox") is True
            ):
                self.session.add(_history(booking, HotelBookingStatus.CONFIRMED.value))
                for guest in request.guests:
                    self.session.add(
                        HotelGuest(
                            hotel_booking_id=booking.id,
                            first_name=guest.first_name,
                            last_name=guest.last_name,
                            email=guest.email,
                            phone_number=guest.phone,
                            occupancy_number=guest.occupancy_number,
                        )
                    )
            else:
                booking.reconciliation_required = True
                booking.failure_reason = "Supplier booking confirmation is pending reconciliation."
            await self.session.commit()
            await self.session.refresh(booking)
        except (ProviderTimeout, ProviderOutcomeUnknown):
            await self._uncertain(
                booking, "LiteAPI booking outcome is unknown; do not retry until reconciled."
            )
        except (ProviderResponseError, ProviderNotFoundError):
            await self._failed(booking, "LiteAPI rejected the booking request.")
        except ProviderError:
            await self._uncertain(
                booking, "LiteAPI booking outcome is unknown; do not retry until reconciled."
            )
        return booking_read(booking, "hotel")

    async def _uncertain(self, booking: HotelBooking, reason: str) -> None:
        await self.session.rollback()
        await self.session.refresh(booking)
        booking.reconciliation_required = True
        booking.failure_reason = reason
        booking.provider_metadata = {
            **(booking.provider_metadata or {}),
            "reconciliation": "manual",
        }
        self.session.add(
            BookingStatusHistory(
                hotel_booking_id=booking.id,
                previous_status=booking.booking_status.value,
                new_status="reconciliation_required",
                reason="Supplier request outcome is uncertain.",
            )
        )
        await self.session.commit()
        await self.session.refresh(booking)

    async def _failed(self, booking: HotelBooking, reason: str) -> None:
        await self.session.rollback()
        await self.session.refresh(booking)
        booking.reconciliation_required = False
        booking.reconciliation_required = False
        booking.failure_reason = reason
        self.session.add(_history(booking, HotelBookingStatus.FAILED.value, reason))
        await self.session.commit()
        await self.session.refresh(booking)


class BookingStatusService:
    async def get(self, session: AsyncSession, user_id: UUID, booking_id: UUID):
        flight = await session.scalar(
            select(FlightBooking).where(
                FlightBooking.id == booking_id, FlightBooking.user_id == user_id
            )
        )
        if flight is not None:
            return booking_read(flight, "flight")
        hotel = await session.scalar(
            select(HotelBooking).where(
                HotelBooking.id == booking_id, HotelBooking.user_id == user_id
            )
        )
        if hotel is not None:
            return booking_read(hotel, "hotel")
        raise AppError("Booking not found", code="booking_not_found", status_code=404)


class BookingReconciliationService:
    def __init__(self, session: AsyncSession, providers: ProviderRegistry) -> None:
        self.session, self.providers = session, providers

    async def reconcile(self, user_id: UUID, booking_id: UUID):
        flight = await self.session.scalar(
            select(FlightBooking)
            .where(FlightBooking.id == booking_id, FlightBooking.user_id == user_id)
            .with_for_update()
        )
        booking: FlightBooking | HotelBooking | None = flight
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
        if not booking.reconciliation_required:
            return booking_read(booking, kind)
        if booking.cancellation_status == "reconciliation_required":
            try:
                if kind == "flight":
                    details = await self.providers.flights.get_order(booking.provider_booking_id)
                    cancellation = details.get("cancellation") or {}
                    if not cancellation.get("confirmed_at"):
                        raise AppError(
                            "Duffel has not confirmed the cancellation; manual investigation "
                            "is required.",
                            code="reconciliation_incomplete",
                            status_code=409,
                        )
                    booking.provider_metadata = {
                        **(booking.provider_metadata or {}),
                        "cancellation_result": cancellation,
                    }
                else:
                    details = await self.providers.hotels.get_booking(booking.provider_booking_id)
                    state = str(details.get("status", "")).upper()
                    if state not in {"CANCELLED", "CANCELLED_WITH_CHARGES", "CANCELED"}:
                        raise AppError(
                            "LiteAPI has not confirmed the cancellation; manual investigation "
                            "is required.",
                            code="reconciliation_incomplete",
                            status_code=409,
                        )
                    booking.provider_metadata = {
                        **(booking.provider_metadata or {}),
                        "cancellation_result": {
                            "status": state,
                            "cancellation_fee": details.get("cancellation_fee"),
                            "refund_amount": details.get("refund_amount"),
                            "currency": details.get("currency"),
                        },
                    }
                booking.cancellation_status = "confirmed"
                booking.reconciliation_required = False
                self.session.add(
                    _history(
                        booking,
                        FlightBookingStatus.CANCELLED.value
                        if kind == "flight"
                        else HotelBookingStatus.CANCELLED.value,
                    )
                )
                await self.session.commit()
                return booking_read(booking, kind)
            except ProviderTimeout:
                await self.session.rollback()
                raise AppError(
                    "Cancellation status remains unknown; manual investigation is required.",
                    code="reconciliation_incomplete",
                    status_code=504,
                ) from None
        if not booking.provider_booking_id and kind == "hotel":
            local_ref = (booking.provider_metadata or {}).get("local_request_id")
            if local_ref:
                matches = await self.providers.hotels.find_booking_by_client_reference(local_ref)
                if (
                    len(matches) == 1
                    and matches[0].get("bookingId")
                    and matches[0].get("clientReference") == local_ref
                ):
                    booking.provider_booking_id = matches[0]["bookingId"]
                    await self.session.commit()
                else:
                    raise AppError(
                        "LiteAPI found no unique booking for this request. Do not retry; "
                        "manual investigation is required.",
                        code="manual_reconciliation_required",
                        status_code=409,
                    )
        if not booking.provider_booking_id:
            raise AppError(
                "Supplier did not return a booking reference. Do not retry; manual provider "
                "investigation is required.",
                code="manual_reconciliation_required",
                status_code=409,
            )
        try:
            if kind == "flight":
                details = await self.providers.flights.get_order(booking.provider_booking_id)
                if details.get("live_mode") is not False:
                    raise AppError(
                        "Supplier mode could not be confirmed",
                        code="reconciliation_incomplete",
                        status_code=409,
                    )
                booking.booking_reference = (
                    details.get("booking_reference") or booking.booking_reference
                )
                booking.provider_metadata = {
                    "live_mode": details.get("live_mode"),
                    "payment_status": details.get("payment_status"),
                    "available_actions": details.get("available_actions", []),
                }
                # Duffel held orders still await payment; this phase does not take payment.
                self.session.add(_history(booking, FlightBookingStatus.PAYMENT_PENDING.value))
            else:
                details = await self.providers.hotels.get_booking(booking.provider_booking_id)
                booking.provider_metadata = {
                    "status": details.get("status"),
                    "cancellation_policies": details.get("cancellationPolicies"),
                }
                if details.get("status") != "CONFIRMED":
                    raise AppError(
                        "Supplier has not confirmed this booking yet",
                        code="reconciliation_incomplete",
                        status_code=409,
                    )
                self.session.add(_history(booking, HotelBookingStatus.CONFIRMED.value))
            booking.reconciliation_required = False
            booking.failure_reason = None
            await self.session.commit()
        except ProviderTimeout:
            await self.session.rollback()
            raise AppError(
                "Supplier status is still unknown; manual investigation may be required.",
                code="reconciliation_incomplete",
                status_code=504,
            ) from None
        return booking_read(booking, kind)


class BookingCancellationService:
    def __init__(self, session: AsyncSession, providers: ProviderRegistry) -> None:
        self.session, self.providers = session, providers

    async def preview(self, user_id: UUID, booking_id: UUID):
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
        if booking.booking_status != (
            FlightBookingStatus.CONFIRMED if kind == "flight" else HotelBookingStatus.CONFIRMED
        ):
            raise AppError(
                "Only confirmed bookings can be cancelled",
                code="booking_not_cancellable",
                status_code=409,
            )
        if not booking.provider_booking_id:
            raise AppError(
                "Supplier booking reference is missing",
                code="booking_not_cancellable",
                status_code=409,
            )
        if kind == "flight":
            details = await self.providers.flights.get_order(booking.provider_booking_id)
            if "cancel" not in details.get("available_actions", []):
                raise AppError(
                    "Duffel does not allow cancellation for this order",
                    code="booking_not_cancellable",
                    status_code=409,
                )
            quote = await self.providers.flights.create_cancellation_quote(
                booking.provider_booking_id
            )
            preview_data = {
                "quote_id": quote["id"],
                "refund_amount": quote.get("refund_amount"),
                "refund_currency": quote.get("refund_currency"),
                "refund_to": quote.get("refund_to"),
                "expires_at": quote.get("expires_at"),
            }
        else:
            details = await self.providers.hotels.get_booking(booking.provider_booking_id)
            policies = details.get("cancellationPolicies")
            if not policies:
                raise AppError(
                    "Current cancellation terms are unavailable, so cancellation cannot be "
                    "approved safely.",
                    code="cancellation_terms_unavailable",
                    status_code=409,
                )
            preview_data = {
                "cancellation_policies": policies,
                "policy_fingerprint": _fingerprint({"policy": policies}),
            }
        booking.cancellation_status = "previewed"
        booking.provider_metadata = {
            **(booking.provider_metadata or {}),
            "cancellation_preview": preview_data,
            "cancellation_previewed_at": datetime.now(UTC).isoformat(),
        }
        await self.session.commit()
        return {
            "booking_id": booking.id,
            "booking_type": kind,
            "cancellation_status": "previewed",
            **preview_data,
        }

    async def confirm(
        self,
        user_id: UUID,
        booking_id: UUID,
        *,
        quote_id: str | None,
        refund_amount: Decimal | None,
        refund_currency: str | None,
        policy_fingerprint: str | None,
    ):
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
        preview = (booking.provider_metadata or {}).get("cancellation_preview") or {}
        if booking.cancellation_status != "previewed":
            raise AppError(
                "A current cancellation preview is required",
                code="stale_cancellation",
                status_code=409,
            )
        previewed_at = datetime.fromisoformat(
            booking.provider_metadata["cancellation_previewed_at"]
        )
        if (datetime.now(UTC) - previewed_at).total_seconds() > 120:
            raise AppError(
                "Cancellation preview expired; request a new preview",
                code="stale_cancellation",
                status_code=409,
            )
        if kind == "flight":
            expires_at = preview.get("expires_at")
            if expires_at and datetime.fromisoformat(
                str(expires_at).replace("Z", "+00:00")
            ) <= datetime.now(UTC):
                raise AppError(
                    "Duffel cancellation quote expired", code="stale_cancellation", status_code=409
                )
            if (
                quote_id != preview.get("quote_id")
                or refund_amount
                != (
                    Decimal(str(preview["refund_amount"]))
                    if preview.get("refund_amount") is not None
                    else None
                )
                or refund_currency != preview.get("refund_currency")
            ):
                raise AppError(
                    "Cancellation approval must match the exact current quote",
                    code="stale_cancellation",
                    status_code=409,
                )
            cancellation_provider = self.providers.flights
        else:
            current = await self.providers.hotels.get_booking(booking.provider_booking_id)
            current_policy = current.get("cancellationPolicies")
            current_fingerprint = (
                _fingerprint({"policy": current_policy}) if current_policy else None
            )
            if (
                not policy_fingerprint
                or current_fingerprint != policy_fingerprint
                or policy_fingerprint != preview.get("policy_fingerprint")
            ):
                raise AppError(
                    "Cancellation terms changed; request a new preview",
                    code="stale_cancellation",
                    status_code=409,
                )
            cancellation_provider = self.providers.hotels
        booking.cancellation_status = "in_progress"
        self.session.add(
            _history(
                booking,
                FlightBookingStatus.CANCELLATION_PENDING.value
                if kind == "flight"
                else HotelBookingStatus.CANCELLATION_PENDING.value,
            )
        )
        await self.session.commit()
        try:
            if kind == "flight":
                result = await cancellation_provider.confirm_cancellation(quote_id)
                confirmed = result.get("confirmed_at") is not None
                cancellation_details = {
                    "confirmed_at": result.get("confirmed_at"),
                    "refund_amount": preview.get("refund_amount"),
                    "refund_currency": preview.get("refund_currency"),
                }
            else:
                result = await cancellation_provider.cancel_booking(booking.provider_booking_id)
                state = str(result.get("status", "")).upper()
                confirmed = state in {"CANCELLED", "CANCELLED_WITH_CHARGES", "CANCELED"}
                cancellation_details = {
                    key: result.get(key)
                    for key in ("status", "cancellation_fee", "refund_amount", "currency")
                }
            booking.provider_metadata = {
                **(booking.provider_metadata or {}),
                "cancellation_result": cancellation_details,
            }
            booking.cancellation_status = "confirmed" if confirmed else "reconciliation_required"
            if confirmed:
                self.session.add(
                    _history(
                        booking,
                        FlightBookingStatus.CANCELLED.value
                        if kind == "flight"
                        else HotelBookingStatus.CANCELLED.value,
                    )
                )
            else:
                booking.reconciliation_required = True
                self.session.add(
                    BookingStatusHistory(
                        flight_booking_id=booking.id if kind == "flight" else None,
                        hotel_booking_id=booking.id if kind == "hotel" else None,
                        previous_status=booking.booking_status.value,
                        new_status="reconciliation_required",
                        reason="Supplier cancellation outcome needs reconciliation.",
                    )
                )
            await self.session.commit()
        except (ProviderResponseError, ProviderNotFoundError):
            await self.session.rollback()
            await self.session.refresh(booking)
            booking.cancellation_status = "failed"
            booking.reconciliation_required = False
            booking.failure_reason = "Supplier rejected the cancellation request."
            self.session.add(
                _history(
                    booking,
                    FlightBookingStatus.CONFIRMED.value
                    if kind == "flight"
                    else HotelBookingStatus.CONFIRMED.value,
                    booking.failure_reason,
                )
            )
            await self.session.commit()
        except (ProviderTimeout, ProviderOutcomeUnknown, ProviderError):
            await self.session.rollback()
            await self.session.refresh(booking)
            booking.cancellation_status = "reconciliation_required"
            booking.reconciliation_required = True
            booking.failure_reason = "Cancellation outcome is unknown; reconcile before retrying."
            self.session.add(
                BookingStatusHistory(
                    flight_booking_id=booking.id if kind == "flight" else None,
                    hotel_booking_id=booking.id if kind == "hotel" else None,
                    previous_status=booking.booking_status.value,
                    new_status="reconciliation_required",
                    reason="Supplier cancellation outcome is uncertain.",
                )
            )
            await self.session.commit()
        return booking_read(booking, kind)
