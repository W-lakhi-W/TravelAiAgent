"""Register only enabled, implemented read-only travel lookup tools."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.registry import AgentContext, ToolDefinition, ToolRegistry
from app.core.config import Settings
from app.providers.registry import ProviderRegistry
from app.services.provider_search import (
    AttractionsInput,
    AttractionsService,
    CoordinateInput,
    FlightSearchInput,
    FlightSearchService,
    ForecastInput,
    GeocodingInput,
    GeocodingService,
    HolidayInput,
    HolidayService,
    HotelOccupancy,
    HotelSearchInput,
    HotelSearchService,
    WeatherService,
)


class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WeatherArgs(_ToolArgs):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    forecast_days: int = Field(default=7, ge=1, le=16)


class GeocodeArgs(_ToolArgs):
    query: str = Field(min_length=2, max_length=200)
    limit: int = Field(default=5, ge=1, le=40)


class CoordinateArgs(_ToolArgs):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class AttractionsArgs(CoordinateArgs):
    radius_meters: int = Field(default=1000, ge=1, le=100_000)
    limit: int = Field(default=20, ge=1, le=100)
    category: str | None = Field(default=None, min_length=1, max_length=80)


class HolidayArgs(_ToolArgs):
    country_code: str = Field(pattern=r"^[A-Za-z]{2}$")
    year: int = Field(ge=1, le=9999)


class SearchFlightsArgs(_ToolArgs):
    origin: str = Field(pattern=r"^[A-Za-z]{3}$")
    destination: str = Field(pattern=r"^[A-Za-z]{3}$")
    departure_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    return_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    adults: int = Field(ge=1, le=9)
    children: int = Field(default=0, ge=0, le=8)
    infants: int = Field(default=0, ge=0, le=8)
    cabin_class: str = Field(
        default="economy", pattern=r"^(economy|premium_economy|business|first)$"
    )
    currency: str = Field(default="USD", pattern=r"^[A-Za-z]{3}$")
    maximum_results: int = Field(default=10, ge=1, le=50)
    sort_by: str = Field(
        default="lowest_price",
        pattern=r"^(lowest_price|shortest_duration|fewest_stops)$",
    )


class SearchHotelsArgs(_ToolArgs):
    hotel_ids: list[str] | None = Field(default=None, min_length=1, max_length=5000)
    city_name: str | None = Field(default=None, min_length=1, max_length=100)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    place_id: str | None = Field(default=None, min_length=1, max_length=256)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    radius: int | None = Field(default=None, gt=0)
    iata_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    check_in_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    check_out_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    occupancies: list[HotelOccupancy] = Field(min_length=1)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    guest_nationality: str = Field(min_length=2, max_length=2)
    maximum_results: int = Field(default=20, ge=1, le=5000)
    star_ratings: list[float] | None = None
    facilities: list[int] | None = None
    refundable_rates_only: bool = False
    sort_by: str = Field(
        default="lowest_price",
        pattern=r"^(lowest_price|highest_guest_rating|star_rating)$",
    )


def register_travel_tools(
    registry: ToolRegistry, providers: ProviderRegistry, settings: Settings
) -> None:
    """Expose tools only for explicitly selected live implementations."""

    def register(name: str, description: str, model: type[BaseModel], handler: Any) -> None:
        if registry.get(name) is None:
            registry.register(ToolDefinition(name, description, model, handler))

    if settings.flight_provider == "duffel":

        async def search_flights(_context: AgentContext, args: SearchFlightsArgs) -> dict[str, Any]:
            result = await FlightSearchService(providers.flights, provider_name="duffel").search(
                FlightSearchInput(**args.model_dump())
            )
            return result.model_dump(mode="json")

        register(
            "search_flights",
            (
                "Search Duffel test-mode flight offers. Requires origin and destination IATA "
                "airport or city codes, departure date, and adult passenger count. Optional "
                "return date, children, infants, cabin class, currency, and result limit. "
                "Results are sandbox data, are not live inventory, and do not book flights. "
                "Ask the user for missing route, date, or passenger details; never guess them."
            ),
            SearchFlightsArgs,
            search_flights,
        )

    if settings.hotel_provider == "liteapi":

        async def search_hotels(_context: AgentContext, args: SearchHotelsArgs) -> dict[str, Any]:
            result = await HotelSearchService(providers.hotels, provider_name="liteapi").search(
                HotelSearchInput(**args.model_dump())
            )
            return result.model_dump(mode="json")

        register(
            "search_hotels",
            (
                "Search LiteAPI for hotel availability, room rates, meal plans, and cancellation "
                "policies. Requires exactly one location method (city plus country, coordinates "
                "and radius, Place ID, IATA code, or hotel IDs), check-in and check-out dates, "
                "room occupancies with adult counts and each child's age, currency, and guest "
                "nationality. Optional star ratings, facility IDs, and refundable-only filter. "
                "Offers may change and are not bookings. Ask for missing location, dates, "
                "occupancy, or nationality; never guess them. Sandbox results are labeled."
            ),
            SearchHotelsArgs,
            search_hotels,
        )

    if settings.weather_provider == "open_meteo":

        async def get_weather(_context: AgentContext, args: WeatherArgs) -> dict[str, Any]:
            result = await WeatherService(providers.weather, provider_name="open_meteo").forecast(
                ForecastInput(
                    latitude=args.latitude,
                    longitude=args.longitude,
                    days=args.forecast_days,
                )
            )
            return result.model_dump(mode="json")

        register(
            "get_weather",
            (
                "Get verified Open-Meteo hourly and daily forecast data for coordinates. "
                "This is a forecast, not an observation."
            ),
            WeatherArgs,
            get_weather,
        )

    if settings.geocoding_provider == "nominatim":

        async def geocode(_context: AgentContext, args: GeocodeArgs) -> dict[str, Any]:
            result = await GeocodingService(providers.geocoding, provider_name="nominatim").search(
                GeocodingInput(**args.model_dump())
            )
            return result.model_dump(mode="json")

        async def reverse_geocode(_context: AgentContext, args: CoordinateArgs) -> dict[str, Any]:
            result = await GeocodingService(providers.geocoding, provider_name="nominatim").reverse(
                CoordinateInput(**args.model_dump())
            )
            return result.model_dump(mode="json")

        register(
            "geocode_location",
            (
                "Resolve a complete user-provided location query to coordinates with Nominatim. "
                "Do not use for autocomplete or personal/confidential addresses."
            ),
            GeocodeArgs,
            geocode,
        )
        register(
            "reverse_geocode_location",
            "Resolve coordinates to a human-readable place using Nominatim.",
            CoordinateArgs,
            reverse_geocode,
        )

    if settings.attractions_provider == "opentripmap":

        async def search_attractions(
            _context: AgentContext, args: AttractionsArgs
        ) -> dict[str, Any]:
            result = await AttractionsService(
                providers.attractions, provider_name="opentripmap"
            ).nearby(AttractionsInput(**args.model_dump()))
            return result.model_dump(mode="json")

        register(
            "search_attractions",
            (
                "Search nearby OpenTripMap points of interest for coordinates. Results carry "
                "provider attribution and may have missing descriptions."
            ),
            AttractionsArgs,
            search_attractions,
        )

    if settings.holidays_provider == "nager_date":

        async def get_public_holidays(_context: AgentContext, args: HolidayArgs) -> dict[str, Any]:
            result = await HolidayService(providers.holidays, provider_name="nager_date").search(
                HolidayInput(**args.model_dump())
            )
            return result.model_dump(mode="json")

        register(
            "get_public_holidays",
            "Get public holiday records by country code and year from Nager.Date Community API v4.",
            HolidayArgs,
            get_public_holidays,
        )
