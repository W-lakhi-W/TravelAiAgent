"""Duffel test-mode flight offer search adapter."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict

from app.providers.errors import (
    ProviderOutcomeUnknown,
    ProviderResponseError,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.providers.http import JsonProvider
from app.providers.schemas import (
    FlightOffer,
    FlightSearchResult,
    FlightSearchSegment,
)


class _DuffelResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: dict[str, Any]


class DuffelProvider(JsonProvider):
    """Search Duffel offers and execute documented order operations."""

    def __init__(
        self,
        client: Any,
        *,
        base_url: str,
        token: str,
        api_version: str = "v2",
        timeout_seconds: float = 30,
        **kwargs: Any,
    ) -> None:
        super().__init__("duffel", client, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.api_version = api_version
        self.timeout_seconds = timeout_seconds

    async def search_flights(self, request: BaseModel) -> FlightSearchResult:
        """Search offers once; this POST is deliberately never retried."""
        if not self.token.startswith("duffel_test_"):
            raise ProviderUnavailable("duffel", "Duffel test-mode credentials are required")
        slices: list[dict[str, str]] = [
            {
                "origin": request.origin,
                "destination": request.destination,
                "departure_date": request.departure_date.isoformat(),
            }
        ]
        if request.return_date:
            slices.append(
                {
                    "origin": request.destination,
                    "destination": request.origin,
                    "departure_date": request.return_date.isoformat(),
                }
            )
        passengers = (
            ([{"type": "adult"}] * request.adults)
            + ([{"type": "child"}] * request.children)
            + ([{"type": "infant_without_seat"}] * request.infants)
        )
        payload = {
            "data": {
                "slices": slices,
                "passengers": passengers,
                "cabin_class": request.cabin_class,
            }
        }
        try:
            async with asyncio.timeout(self.timeout_seconds):
                response = await self.request_json(
                    "POST",
                    f"{self.base_url}/air/offer_requests?return_offers=true",
                    body=payload,
                    headers={
                        "Authorization": f"Bearer {self.token}",
                        "Duffel-Version": self.api_version,
                        "Accept": "application/json",
                    },
                    retry_post=False,
                    timeout=self.timeout_seconds,
                )
        except TimeoutError:
            raise ProviderTimeout("duffel", "Provider request timed out", retryable=True) from None
        parsed = self.validate(response, _DuffelResponse).data
        if parsed.get("live_mode") is not False:
            raise ProviderResponseError("duffel", "Duffel did not return test-mode results")
        normalized = [self._offer(offer) for offer in parsed.get("offers", [])]
        normalized = [offer for offer in normalized if offer is not None]
        return FlightSearchResult(
            provider="duffel",
            source_mode="sandbox",
            retrieved_at=datetime.now(UTC),
            offers=normalized,
            warnings=[
                "Duffel sandbox results may not reflect live schedules or prices.",
                (
                    "Duffel returns the currency attached to each offer; "
                    "no currency conversion is applied."
                ),
            ],
        )

    async def get_offer(self, offer_id: str) -> FlightOffer:
        """Fetch one current Duffel offer. GET is safe to retry through the shared client."""
        if not self.token.startswith("duffel_test_"):
            raise ProviderUnavailable("duffel", "Duffel test-mode credentials are required")
        if not offer_id or len(offer_id) > 240:
            raise ProviderResponseError("duffel", "Invalid offer reference")
        response = await self.request_json(
            "GET",
            f"{self.base_url}/air/offers/{offer_id}",
            params={"return_available_services": "true"},
            headers={
                "Authorization": f"Bearer {self.token}",
                "Duffel-Version": self.api_version,
                "Accept": "application/json",
            },
            timeout=self.timeout_seconds,
        )
        parsed = self.validate(response, _DuffelResponse).data
        if parsed.get("live_mode") is not False:
            raise ProviderResponseError("duffel", "Duffel did not return test-mode results")
        offer = self._offer(parsed)
        if offer is None or offer.offer_id != offer_id:
            raise ProviderResponseError("duffel", "Duffel returned an invalid flight offer")
        # Kept separately because this single-offer endpoint may include add-on services.
        offer.fare_conditions = {
            **offer.fare_conditions,
            "available_services": parsed.get("available_services") or [],
        }
        return offer

    async def create_order(self, order_data: dict[str, Any]) -> dict[str, Any]:
        """Submit one test-mode order request without automatic POST retries."""
        if not self.token.startswith("duffel_test_"):
            raise ProviderUnavailable("duffel", "Duffel test-mode credentials are required")
        payload = await self.request_json(
            "POST",
            f"{self.base_url}/air/orders",
            body={"data": order_data},
            headers={
                "Authorization": f"Bearer {self.token}",
                "Duffel-Version": self.api_version,
                "Accept": "application/json",
            },
            retry_post=False,
            timeout=self.timeout_seconds,
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProviderOutcomeUnknown("duffel", "Order response is ambiguous")
        return data

    async def get_order(self, order_id: str) -> dict[str, Any]:
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/air/orders/{order_id}",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Duffel-Version": self.api_version,
                "Accept": "application/json",
            },
            timeout=self.timeout_seconds,
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProviderResponseError("duffel", "Duffel returned an invalid order response")
        return data

    async def create_cancellation_quote(self, order_id: str) -> dict[str, Any]:
        payload = await self.request_json(
            "POST",
            f"{self.base_url}/air/order_cancellations",
            body={"data": {"order_id": order_id}},
            headers={
                "Authorization": f"Bearer {self.token}",
                "Duffel-Version": self.api_version,
                "Accept": "application/json",
            },
            retry_post=False,
            timeout=self.timeout_seconds,
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not data.get("id"):
            raise ProviderResponseError("duffel", "Duffel returned an invalid cancellation quote")
        return data

    async def confirm_cancellation(self, quote_id: str) -> dict[str, Any]:
        payload = await self.request_json(
            "POST",
            f"{self.base_url}/air/order_cancellations/{quote_id}/actions/confirm",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Duffel-Version": self.api_version,
                "Accept": "application/json",
            },
            retry_post=False,
            timeout=self.timeout_seconds,
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise ProviderResponseError(
                "duffel", "Duffel returned an invalid cancellation response"
            )
        return data

    @classmethod
    def _offer(cls, raw: Any) -> FlightOffer | None:
        if not isinstance(raw, dict):
            return None
        try:
            price = Decimal(str(raw["total_amount"]))
            currency = str(raw["total_currency"]).upper()
            offer_id = str(raw["id"])
            raw_slices = raw.get("slices", [])
            segments: list[FlightSearchSegment] = []
            total_duration = 0
            duration_known = True
            stops = 0
            for slice_item in raw_slices:
                slice_segments = slice_item.get("segments", [])
                stops += max(0, len(slice_segments) - 1)
                for segment in slice_segments:
                    origin, destination = segment.get("origin", {}), segment.get("destination", {})
                    depart = cls._timestamp(segment.get("departing_at"), origin.get("time_zone"))
                    arrive = cls._timestamp(
                        segment.get("arriving_at"), destination.get("time_zone")
                    )
                    if depart is None or arrive is None:
                        continue
                    total_duration += int((arrive - depart).total_seconds())
                    carrier = segment.get("marketing_carrier") or {}
                    operating = segment.get("operating_carrier") or {}
                    pax = (segment.get("passengers") or [{}])[0]
                    segments.append(
                        FlightSearchSegment(
                            departure_airport_code=origin.get("iata_code"),
                            departure_airport_name=origin.get("name"),
                            departure_at=depart,
                            arrival_airport_code=destination.get("iata_code"),
                            arrival_airport_name=destination.get("name"),
                            arrival_at=arrive,
                            marketing_carrier=carrier.get("name"),
                            operating_carrier=operating.get("name"),
                            flight_number=(carrier.get("iata_code") or "")
                            + str(segment.get("marketing_carrier_flight_number") or ""),
                            cabin_class=pax.get("cabin_class"),
                        )
                    )
            expiry = cls._timestamp(raw.get("expires_at"), None)
            baggage = [
                bag
                for slice_item in raw_slices
                for segment in slice_item.get("segments", [])
                for pax in segment.get("passengers", [])
                for bag in pax.get("baggages", [])
            ]
            if not segments:
                duration_known = False
            return FlightOffer(
                offer_id=offer_id,
                provider="duffel",
                source_mode="sandbox",
                price=price,
                currency=currency,
                total_duration_seconds=total_duration if duration_known else None,
                number_of_stops=stops if duration_known else None,
                airline=next(
                    (item.marketing_carrier for item in segments if item.marketing_carrier), None
                ),
                segments=segments,
                cabin_class=next((item.cabin_class for item in segments if item.cabin_class), None),
                baggage_allowance=baggage,
                fare_conditions={"conditions": raw.get("conditions")}
                if raw.get("conditions")
                else {},
                expires_at=expiry,
                is_expired=expiry <= datetime.now(UTC) if expiry is not None else None,
                payment_requirements=raw.get("payment_requirements") or {},
            )
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise ProviderResponseError(
                "duffel", "Duffel returned an invalid flight offer"
            ) from exc

    @staticmethod
    def _timestamp(value: Any, timezone: Any) -> datetime | None:
        if not value:
            return None
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            try:
                parsed = parsed.replace(tzinfo=ZoneInfo(str(timezone)))
            except (ZoneInfoNotFoundError, TypeError):
                return None
        return parsed
