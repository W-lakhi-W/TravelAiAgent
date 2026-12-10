"""Offline-safe providers that return no fabricated travel facts."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from app.providers.errors import ProviderUnavailable
from app.providers.schemas import (
    ChatCompletion,
    ChatMessage,
    CountryInfo,
    FlightPriceDiscovery,
    FlightSearchResult,
    FlightState,
    Forecast,
    HotelRateDiscovery,
    HotelSearchResult,
    Location,
    PointOfInterest,
    PublicHoliday,
    RouteResult,
    SourceInfo,
)


class MockProviders:
    """Offline provider set; factual travel data is empty or explicitly unavailable."""

    async def reverse(self, latitude: float, longitude: float) -> Location | None:
        return None

    async def search_locations(self, query: str, *, count: int = 10) -> list[Location]:
        return []

    async def forecast(
        self, latitude: float, longitude: float, *, days: int = 7
    ) -> Forecast | None:
        return None

    async def public_holidays(self, country_code: str, year: int) -> list[PublicHoliday]:
        return []

    async def nearby(
        self, latitude: float, longitude: float, *, radius_meters: int = 1000, limit: int = 50
    ) -> list[PointOfInterest]:
        return []

    async def nearby_features(
        self, latitude: float, longitude: float, *, radius_meters: int = 1000
    ) -> list[PointOfInterest]:
        return []

    async def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        profile: Literal["driving", "walking", "cycling"] = "driving",
    ) -> RouteResult | None:
        return None

    async def states(
        self, *, icao24: str | None = None, **bounds: float | None
    ) -> list[FlightState]:
        return []

    async def by_alpha2(self, country_code: str) -> CountryInfo | None:
        return None

    async def search(self, query: str, *, limit: int = 5) -> list[Location]:
        return []

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        max_tokens: int = 800,
    ) -> ChatCompletion:
        return ChatCompletion(
            content="Mock mode is enabled. No live provider data was fetched or verified.",
            model="mock",
            source=SourceInfo(provider="mock", commercial_use="allowed"),
        )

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
        raise ProviderUnavailable("mock", "Mock mode does not invent hotel rates or availability")

    async def search_hotels(self, request: Any) -> HotelSearchResult:
        """Return no offers in mock mode instead of fabricating hotel rates."""
        return HotelSearchResult(
            provider="mock",
            source_mode="mock",
            retrieved_at=datetime.now(UTC),
            hotels=[],
            warnings=["Mock mode is offline and does not generate hotel rates or availability."],
        )


class MockFlightPriceProvider:
    """Offline flight search port that refuses to invent prices."""

    async def search(
        self,
        departure_id: str,
        arrival_id: str,
        outbound_date: str,
        *,
        return_date: str | None = None,
        currency: str = "USD",
        adults: int = 1,
    ) -> FlightPriceDiscovery:
        raise ProviderUnavailable("mock", "Mock mode does not invent flight prices")

    async def search_flights(self, request: Any) -> FlightSearchResult:
        """Return an explicit empty mock response instead of fabricating fares."""
        return FlightSearchResult(
            provider="mock",
            source_mode="mock",
            retrieved_at=datetime.now(UTC),
            offers=[],
            warnings=["Mock mode is offline and does not generate flight offers."],
        )


class MockPaymentProvider:
    """A deterministic-shape payment mock that never reports a paid transaction."""

    async def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: dict[str, str]
    ) -> dict[str, Any]:
        return {
            "id": f"order_mock_{uuid4().hex}",
            "amount": amount,
            "currency": currency,
            "receipt": receipt,
            "status": "created",
            "notes": notes,
        }

    async def fetch_payment(self, payment_id: str) -> dict[str, Any]:
        raise ProviderUnavailable("mock", "Mock mode does not invent a payment result")

    async def fetch_order_payments(self, order_id: str) -> list[dict[str, Any]]:
        raise ProviderUnavailable("mock", "Mock mode does not invent payment attempts")

    async def fetch_refund(self, refund_id: str) -> dict[str, Any]:
        raise ProviderUnavailable("mock", "Mock mode does not invent refund results")

    async def create_refund(self, *, payment_id: str, amount: int, receipt: str) -> dict[str, Any]:
        raise ProviderUnavailable("mock", "Mock mode does not issue payment refunds")

