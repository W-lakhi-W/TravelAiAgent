"""LiteAPI hotel availability, rates, and controlled booking operations."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pycountry import currencies
from pydantic import BaseModel, ConfigDict, ValidationError

from app.providers.errors import (
    ProviderOutcomeUnknown,
    ProviderResponseError,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.providers.http import JsonProvider
from app.providers.schemas import (
    HotelCancellationPolicy,
    HotelOccupancyRate,
    HotelOffer,
    HotelRateDiscovery,
    HotelRoomRate,
    HotelSearchResult,
    HotelTaxOrFee,
    SourceInfo,
)


class _LiteRatesResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: list[dict[str, Any]]
    hotels: list[dict[str, Any]] | None = None
    sandbox: bool | None = None
    error: dict[str, Any] | None = None


class LiteAPIProvider(JsonProvider):
    """Search, revalidate, and book LiteAPI rates through safe provider operations."""

    def __init__(
        self,
        *args: Any,
        base_url: str,
        api_key: str | None,
        timeout_seconds: float = 30,
        max_results: int = 50,
        source_mode: str = "sandbox",
        booking_base_url: str = "https://book.liteapi.travel/v3.0",
        **kwargs: Any,
    ) -> None:
        super().__init__("liteapi", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_results = max_results
        self.source_mode = source_mode
        self.booking_base_url = booking_base_url.rstrip("/")

    async def prebook_rate(self, offer_id: str) -> dict[str, Any]:
        """Revalidate a rate using LiteAPI's documented prebook operation.

        This POST can create supplier-side prebook state. It is intentionally sent once,
        without retries, including after transport errors with an uncertain outcome.
        """
        if not self.api_key:
            raise ProviderUnavailable("liteapi", "LiteAPI key is not configured")
        if not offer_id or len(offer_id) > 240:
            raise ProviderResponseError("liteapi", "Invalid offer reference")
        try:
            async with asyncio.timeout(self.timeout_seconds):
                payload = await self.request_json(
                    "POST",
                    f"{self.booking_base_url}/rates/prebook",
                    body={"offerId": offer_id, "usePaymentSdk": False},
                    headers={"X-API-Key": self.api_key},
                    timeout=self.timeout_seconds,
                    retry_post=False,
                )
        except TimeoutError:
            raise ProviderTimeout(
                "liteapi",
                "Prebook outcome is uncertain; do not retry automatically",
                retryable=False,
            ) from None
        if not isinstance(payload, dict):
            raise ProviderResponseError("liteapi", "LiteAPI returned an invalid prebook response")
        data = payload.get("data", payload)
        if isinstance(data, list):
            data = data[0] if len(data) == 1 else None
        if not isinstance(data, dict) or not data.get("prebookId"):
            raise ProviderResponseError("liteapi", "LiteAPI returned an invalid prebook response")
        # Providers may use either a nested retail-rate object or a top-level total.
        retail = data.get("offerRetailRate") or data.get("retailRate") or {}
        if not isinstance(retail, dict):
            retail = {}
        amount = retail.get("amount", data.get("price", data.get("totalAmount")))
        currency = retail.get("currency", data.get("currency"))
        if amount is None or not currency:
            raise ProviderResponseError("liteapi", "LiteAPI prebook response omitted its price")
        try:
            from decimal import Decimal, InvalidOperation

            price = Decimal(str(amount))
            if not price.is_finite() or price < 0 or len(str(currency)) != 3:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            raise ProviderResponseError(
                "liteapi", "LiteAPI returned an invalid prebook price"
            ) from None
        return {
            "prebook_id": str(data["prebookId"]),
            "price": price,
            "currency": str(currency).upper(),
            "expires_at": data.get("expiresAt") or data.get("expires_at"),
            "conditions": data.get("cancellationPolicies") or data.get("cancellation_policy"),
            "refundable": data.get("refundable"),
            "payment_types": data.get("paymentTypes") or [],
            "sandbox": data.get("sandbox"),
            "raw": data,
        }

    async def book_rate(
        self,
        *,
        prebook_id: str,
        client_reference: str,
        holder: dict[str, str],
        guests: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Create one hotel booking; only sandbox callers may use account-card simulation."""
        if not self.api_key:
            raise ProviderUnavailable("liteapi", "LiteAPI key is not configured")
        if self.source_mode != "sandbox":
            raise ProviderUnavailable("liteapi", "Hotel booking is disabled outside sandbox mode")
        normalized_guests = [
            {
                "occupancyNumber": guest["occupancy_number"],
                "firstName": guest["first_name"],
                "lastName": guest["last_name"],
                "email": guest["email"],
                **({"phone": guest["phone"]} if guest.get("phone") else {}),
            }
            for guest in guests
        ]
        payload = await self.request_json(
            "POST",
            f"{self.booking_base_url}/rates/book",
            body={
                "prebookId": prebook_id,
                "clientReference": client_reference,
                "holder": holder,
                "guests": normalized_guests,
                "payment": {"method": "ACC_CREDIT_CARD"},
            },
            headers={"X-API-Key": self.api_key},
            retry_post=False,
            timeout=self.timeout_seconds,
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not data.get("bookingId"):
            raise ProviderOutcomeUnknown("liteapi", "Booking response is ambiguous")
        return data

    async def get_booking(self, booking_id: str) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderUnavailable("liteapi", "LiteAPI key is not configured")
        payload = await self.request_json(
            "GET",
            f"{self.booking_base_url}/bookings/{booking_id}",
            headers={"X-API-Key": self.api_key},
            timeout=self.timeout_seconds,
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProviderResponseError("liteapi", "LiteAPI returned an invalid booking response")
        return data

    async def find_booking_by_client_reference(self, client_reference: str) -> list[dict[str, Any]]:
        """Reconcile a lost book response using LiteAPI's documented reference lookup."""
        if not self.api_key:
            raise ProviderUnavailable("liteapi", "LiteAPI key is not configured")
        payload = await self.request_json(
            "GET",
            f"{self.booking_base_url}/bookings",
            params={"clientReference": client_reference},
            headers={"X-API-Key": self.api_key},
            timeout=self.timeout_seconds,
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            raise ProviderResponseError("liteapi", "LiteAPI returned an invalid booking lookup")
        return data

    async def cancel_booking(self, booking_id: str) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderUnavailable("liteapi", "LiteAPI key is not configured")
        payload = await self.request_json(
            "PUT",
            f"{self.booking_base_url}/bookings/{booking_id}",
            headers={"X-API-Key": self.api_key},
            retry_post=False,
            timeout=self.timeout_seconds,
        )
        if payload is None:
            raise ProviderOutcomeUnknown(
                "liteapi", "Cancellation response had no status; reconcile before retrying"
            )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProviderResponseError(
                "liteapi", "LiteAPI returned an invalid cancellation response"
            )
        return data

    async def search_hotels(self, request: Any) -> HotelSearchResult:
        """Retrieve current hotel offers; the request does not reserve inventory."""
        if not self.api_key:
            raise ProviderUnavailable("liteapi", "LiteAPI key is not configured")
        body: dict[str, Any] = {
            "occupancies": [
                occupancy.model_dump(exclude_none=True) for occupancy in request.occupancies
            ],
            "currency": request.currency,
            "guestNationality": request.guest_nationality,
            "checkin": request.checkin.isoformat(),
            "checkout": request.checkout.isoformat(),
            "limit": min(request.maximum_results, self.max_results),
            "timeout": min(max(1, int(self.timeout_seconds)), 30),
            "roomMapping": True,
            "includeHotelData": True,
        }
        if request.hotel_ids is not None:
            body["hotelIds"] = request.hotel_ids
        elif request.city_name is not None:
            body["cityName"] = request.city_name
            body["countryCode"] = request.country_code
        elif request.place_id is not None:
            body["placeId"] = request.place_id
        elif request.latitude is not None:
            body["latitude"] = request.latitude
            body["longitude"] = request.longitude
            body["radius"] = request.radius
        elif request.iata_code is not None:
            body["iataCode"] = request.iata_code.upper()
        if request.star_ratings:
            body["starRating"] = request.star_ratings
        if request.facilities:
            body["facilities"] = request.facilities
        if request.refundable_rates_only:
            body["refundableRatesOnly"] = True

        payload = await self._post_rates(body)
        if payload is None:
            return self._result([], self.source_mode)
        response = self._parse_response(payload)
        actual_mode = self.source_mode
        if response.sandbox is not None:
            actual_mode = "sandbox" if response.sandbox else "live"
            if actual_mode != self.source_mode:
                raise ProviderResponseError(
                    "liteapi", "LiteAPI response mode does not match configured source mode"
                )
        hotel_details = {
            str(hotel.get("id") or hotel.get("hotelId")): hotel
            for hotel in response.hotels or []
            if hotel.get("id") is not None or hotel.get("hotelId") is not None
        }
        try:
            hotels = [
                self._hotel(item, hotel_details.get(str(item.get("hotelId")), {}))
                for item in response.data
            ]
        except (ValidationError, AttributeError, TypeError, ValueError) as exc:
            raise ProviderResponseError("liteapi", "LiteAPI returned invalid hotel data") from exc
        return self._result(hotels, actual_mode)

    async def rates(
        self,
        hotel_ids: list[str],
        *,
        checkin: str,
        checkout: str,
        guest_nationality: str,
        currency: str = "USD",
        adults: int = 1,
    ) -> HotelRateDiscovery:
        """Compatibility operation for existing hotel-ID-only service callers."""
        if not self.api_key:
            raise ProviderUnavailable("liteapi", "LiteAPI key is not configured")
        payload = await self._post_rates(
            {
                "hotelIds": hotel_ids,
                "occupancies": [{"adults": adults}],
                "currency": currency,
                "guestNationality": guest_nationality.upper(),
                "checkin": checkin,
                "checkout": checkout,
                "roomMapping": True,
                "includeHotelData": True,
            }
        )
        if payload is None:
            raw_data: dict[str, Any] = {"data": [], "sandbox": self.source_mode == "sandbox"}
        else:
            response = self._parse_response(payload)
            raw_data = {
                "data": response.data,
                "hotels": response.hotels,
                "sandbox": response.sandbox,
            }
        return HotelRateDiscovery(
            retrieved_at=datetime.now(UTC),
            currency=currency.upper(),
            data=raw_data,
            source=SourceInfo(provider="liteapi", commercial_use="check_terms"),
        )

    async def _post_rates(self, body: dict[str, Any]) -> Any:
        try:
            async with asyncio.timeout(self.timeout_seconds):
                return await self.request_json(
                    "POST",
                    f"{self.base_url}/hotels/rates",
                    body=body,
                    headers={"X-API-Key": self.api_key or ""},
                    timeout=self.timeout_seconds,
                    retry_post=False,
                )
        except TimeoutError:
            raise ProviderTimeout("liteapi", "Provider request timed out", retryable=True) from None

    def _parse_response(self, payload: Any) -> _LiteRatesResponse:
        if isinstance(payload, dict) and payload.get("error") is not None:
            raise ProviderResponseError("liteapi", "LiteAPI reported a hotel search error")
        try:
            return self.validate(payload, _LiteRatesResponse)
        except ProviderResponseError:
            raise

    @staticmethod
    def _result(hotels: list[HotelOffer], source_mode: str) -> HotelSearchResult:
        return HotelSearchResult(
            provider="liteapi",
            source_mode=source_mode,
            retrieved_at=datetime.now(UTC),
            hotels=hotels,
            warnings=[
                f"Results are {source_mode} rates and can change; "
                "verify the selected offer again before booking."
            ],
        )

    @classmethod
    def _hotel(cls, raw: dict[str, Any], detail: dict[str, Any]) -> HotelOffer:
        hotel_id = str(raw.get("hotelId") or detail.get("id") or detail.get("hotelId") or "")
        if not hotel_id:
            raise ProviderResponseError("liteapi", "LiteAPI returned a hotel without an ID")
        source = {**raw, **detail}
        room_types = raw.get("roomTypes") or []
        if not isinstance(room_types, list):
            raise ProviderResponseError("liteapi", "LiteAPI returned invalid room types")
        return HotelOffer(
            hotel_id=hotel_id,
            provider="liteapi",
            hotel_name=source.get("name"),
            address=source.get("address"),
            city=source.get("city"),
            country=source.get("country"),
            latitude=source.get("latitude"),
            longitude=source.get("longitude"),
            star_rating=source.get("starRating"),
            guest_rating=source.get("rating"),
            review_count=source.get("reviewCount"),
            images=cls._images(source),
            amenities=cls._string_list(source.get("amenities")),
            rates=[cls._room_rate(room) for room in room_types if isinstance(room, dict)],
        )

    @classmethod
    def _room_rate(cls, raw: dict[str, Any]) -> HotelRoomRate:
        raw_rates = raw.get("rates")
        if not isinstance(raw_rates, list):
            raw_rates = []
        occupancy_rates = [
            cls._occupancy_rate(rate) for rate in raw_rates if isinstance(rate, dict)
        ]
        retail = raw.get("offerRetailRate")
        total_price = cls._decimal(retail.get("amount")) if isinstance(retail, dict) else None
        currency = retail.get("currency") if isinstance(retail, dict) else None
        if (
            total_price is None
            and occupancy_rates
            and all(
                rate.total_price is not None and rate.currency == occupancy_rates[0].currency
                for rate in occupancy_rates
            )
        ):
            total_price = sum(
                (rate.total_price for rate in occupancy_rates if rate.total_price is not None),
                Decimal(0),
            )
            currency = occupancy_rates[0].currency
        first_rate = raw_rates[0] if raw_rates and isinstance(raw_rates[0], dict) else {}
        policy_source = raw.get("cancellationPolicies") or first_rate.get("cancellationPolicies")
        cancellation = cls._policies(policy_source)
        refundable_tag = (policy_source or {}).get("refundableTag")
        tax_source = retail.get("taxesAndFees") if isinstance(retail, dict) else None
        if tax_source is None and occupancy_rates:
            tax_output = [
                item
                for occupancy_rate in occupancy_rates
                for item in occupancy_rate.taxes_and_fees or []
            ] or None
        else:
            tax_output = cls._fees(tax_source)
        if cancellation is None:
            cancellation = [
                policy
                for occupancy_rate in occupancy_rates
                for policy in occupancy_rate.cancellation_policies or []
            ] or None
        if refundable_tag not in {"RFN", "NRFN"} and occupancy_rates:
            tags = {rate.refundable for rate in occupancy_rates}
            refundable = tags.pop() if len(tags) == 1 else None
        else:
            refundable = refundable_tag == "RFN" if refundable_tag in {"RFN", "NRFN"} else None
        return HotelRoomRate(
            room_id=raw.get("roomTypeId"),
            mapped_room_id=next(
                (
                    rate.get("mappedRoomId")
                    for rate in raw_rates
                    if isinstance(rate, dict) and rate.get("mappedRoomId") is not None
                ),
                None,
            ),
            room_name=next(
                (
                    rate.get("name")
                    for rate in raw_rates
                    if isinstance(rate, dict) and rate.get("name")
                ),
                None,
            ),
            offer_id=raw.get("offerId"),
            board_name=next(
                (
                    rate.get("boardName")
                    for rate in raw_rates
                    if isinstance(rate, dict) and rate.get("boardName")
                ),
                None,
            ),
            total_price=total_price,
            currency=cls._currency(currency),
            taxes_and_fees=tax_output,
            cancellation_policies=cancellation,
            refundable=refundable,
            payment_types=cls._string_list(raw.get("paymentTypes"))
            or next(
                (
                    cls._string_list(rate.get("paymentTypes"))
                    for rate in raw_rates
                    if isinstance(rate, dict) and rate.get("paymentTypes")
                ),
                None,
            ),
            occupancy_rates=occupancy_rates,
        )

    @classmethod
    def _occupancy_rate(cls, raw: dict[str, Any]) -> HotelOccupancyRate:
        retail = raw.get("retailRate") or {}
        total = retail.get("total") or []
        price_data = total[0] if total and isinstance(total[0], dict) else {}
        policies = cls._policies(raw.get("cancellationPolicies"))
        refundable_tag = (raw.get("cancellationPolicies") or {}).get("refundableTag")
        return HotelOccupancyRate(
            rate_id=raw.get("rateId"),
            occupancy_number=raw.get("occupancyNumber"),
            total_price=cls._decimal(price_data.get("amount")),
            currency=cls._currency(price_data.get("currency")),
            taxes_and_fees=cls._fees(retail.get("taxesAndFees")),
            cancellation_policies=policies,
            refundable=(refundable_tag == "RFN") if refundable_tag in {"RFN", "NRFN"} else None,
        )

    @classmethod
    def _policies(cls, raw: Any) -> list[HotelCancellationPolicy] | None:
        if not isinstance(raw, dict):
            return None
        policies = raw.get("cancelPolicyInfos")
        if not isinstance(policies, list):
            return None
        output: list[HotelCancellationPolicy] = []
        for item in policies:
            if not isinstance(item, dict):
                continue
            local = item.get("cancelTime")
            timezone = item.get("timezone")
            cancel_at = cls._aware_time(local, timezone)
            output.append(
                HotelCancellationPolicy(
                    cancel_at=cancel_at,
                    local_deadline=str(local) if local and cancel_at is None else None,
                    timezone=timezone,
                    amount=cls._decimal(item.get("amount")),
                    currency=cls._currency(item.get("currency")),
                    penalty_type=item.get("type"),
                )
            )
        return output

    @classmethod
    def _fees(cls, raw: Any) -> list[HotelTaxOrFee] | None:
        if not isinstance(raw, list):
            return None
        return [
            HotelTaxOrFee(
                included=item.get("included"),
                description=item.get("description"),
                amount=cls._decimal(item.get("amount")),
                currency=item.get("currency"),
            )
            for item in raw
            if isinstance(item, dict)
        ]

    @staticmethod
    def _decimal(value: Any) -> Decimal | None:
        if value is None:
            return None
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            raise ProviderResponseError(
                "liteapi", "LiteAPI returned an invalid monetary value"
            ) from None

    @staticmethod
    def _currency(value: Any) -> str | None:
        if value is None:
            return None
        code = str(value).upper()
        if currencies.get(alpha_3=code) is None:
            raise ProviderResponseError("liteapi", "LiteAPI returned an invalid currency code")
        return code

    @staticmethod
    def _aware_time(value: Any, timezone: Any) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed
            if not timezone:
                return None
            parsed = parsed.replace(tzinfo=ZoneInfo(str(timezone)))
            return parsed
        except (ValueError, ZoneInfoNotFoundError):
            return None

    @staticmethod
    def _images(source: dict[str, Any]) -> list[str] | None:
        images = source.get("images")
        if isinstance(images, list):
            return [image for image in images if isinstance(image, str)]
        main_photo = source.get("main_photo")
        return [main_photo] if isinstance(main_photo, str) else None

    @staticmethod
    def _string_list(value: Any) -> list[str] | None:
        return (
            [item for item in value if isinstance(item, str)] if isinstance(value, list) else None
        )


# Keep the previous exported class name for backwards compatibility.
LiteApiSandboxProvider = LiteAPIProvider
