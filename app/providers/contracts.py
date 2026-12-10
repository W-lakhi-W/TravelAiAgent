"""Provider-facing ports used by application services and dependency injection."""

from typing import Any, Literal, Protocol

from app.providers.schemas import (
    AttractionDetails,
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
)


class GeocodingPort(Protocol):
    """Location search port."""

    async def search(self, query: str, *, limit: int = 5) -> list[Location]: ...


class ReverseGeocodingPort(GeocodingPort, Protocol):
    """Forward and reverse geocoding port."""

    async def reverse(self, latitude: float, longitude: float) -> Location | None: ...


class WeatherPort(Protocol):
    """Forecast lookup port."""

    async def forecast(
        self, latitude: float, longitude: float, *, days: int = 7
    ) -> Forecast | None: ...


class OpenMeteoPort(WeatherPort, Protocol):
    """Open-Meteo geocoding and forecast port."""

    async def search_locations(self, query: str, *, count: int = 10) -> list[Location]: ...


class PoiPort(Protocol):
    """Nearby attractions and map features port."""

    async def nearby(
        self, latitude: float, longitude: float, *, radius_meters: int = 1000
    ) -> list[PointOfInterest]: ...


class MapFeaturesPort(Protocol):
    """Nearby OSM map feature port."""

    async def nearby_features(
        self, latitude: float, longitude: float, *, radius_meters: int = 1000
    ) -> list[PointOfInterest]: ...


class RoutingPort(Protocol):
    """Route calculation port."""

    async def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        profile: Literal["driving", "walking", "cycling"] = "driving",
    ) -> RouteResult | None: ...


class FlightTrackingPort(Protocol):
    """Live aircraft tracking port."""

    async def states(
        self, *, icao24: str | None = None, **bounds: float | None
    ) -> list[FlightState]: ...


class CountryPort(Protocol):
    """Country reference lookup port."""

    async def by_alpha2(self, country_code: str) -> CountryInfo | None: ...


class HolidayPort(Protocol):
    """Public holiday lookup port."""

    async def public_holidays(self, country_code: str, year: int) -> list[PublicHoliday]: ...


class HolidaysProvider(HolidayPort, Protocol):
    """Provider-independent public holiday lookup."""


class PaymentProvider(Protocol):
    """Payment-gateway primitives; provider responses never fulfill a travel booking."""

    async def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: dict[str, str]
    ) -> dict[str, Any]: ...

    async def fetch_payment(self, payment_id: str) -> dict[str, Any]: ...

    async def fetch_order_payments(self, order_id: str) -> list[dict[str, Any]]: ...

    async def create_refund(
        self, *, payment_id: str, amount: int, receipt: str
    ) -> dict[str, Any]: ...

    async def fetch_refund(self, refund_id: str) -> dict[str, Any]: ...


class LlmPort(Protocol):
    """LLM chat completion port."""

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        max_tokens: int = 800,
    ) -> ChatCompletion: ...


class FlightPricePort(Protocol):
    """Optional flight-price discovery port."""

    async def search(
        self,
        departure_id: str,
        arrival_id: str,
        outbound_date: str,
        *,
        return_date: str | None = None,
        currency: str = "USD",
        adults: int = 1,
    ) -> FlightPriceDiscovery: ...


class HotelRatePort(Protocol):
    """Optional hotel-rate search port."""

    async def rates(
        self,
        hotel_ids: list[str],
        *,
        checkin: str,
        checkout: str,
        guest_nationality: str,
        currency: str = "USD",
        adults: int = 1,
    ) -> HotelRateDiscovery: ...


class FlightProvider(FlightPricePort, Protocol):
    """Provider-independent flight discovery; results are not bookings."""

    async def search_flights(self, request: Any) -> FlightSearchResult: ...


class HotelProvider(HotelRatePort, Protocol):
    """Provider-independent hotel rate discovery; no reservation is created."""

    async def search_hotels(self, request: Any) -> HotelSearchResult: ...


class WeatherProvider(WeatherPort, Protocol):
    """Provider-independent forecast contract."""


class GeocodingProvider(Protocol):
    """Provider-independent forward and reverse geocoding contract."""

    async def search(self, query: str, *, limit: int = 5) -> list[Location]: ...

    async def reverse(self, latitude: float, longitude: float) -> Location | None: ...


class AttractionsProvider(PoiPort, Protocol):
    """Provider-independent attraction discovery contract."""

    async def nearby(
        self,
        latitude: float,
        longitude: float,
        *,
        radius_meters: int = 1000,
        limit: int = 50,
    ) -> list[PointOfInterest]: ...

    async def details(self, provider_id: str) -> AttractionDetails | None: ...
