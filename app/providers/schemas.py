"""Pydantic result models shared by live providers and mock implementations."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ProviderModel(BaseModel):
    """Base for normalized provider data."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class SourceInfo(ProviderModel):
    """Origin and usage information attached to returned data."""

    provider: str
    attribution: str | None = None
    license: str | None = None
    commercial_use: Literal["allowed", "restricted", "check_terms"] = "check_terms"


class Location(ProviderModel):
    """A geocoded location."""

    name: str
    latitude: float
    longitude: float
    country_code: str | None = None
    country: str | None = None
    region: str | None = None
    source: SourceInfo


class Forecast(ProviderModel):
    """Forecast data for one location; values are forecasts, not observations."""

    latitude: float
    longitude: float
    timezone: str
    time: list[str]
    temperature_2m: list[float | None] = Field(alias="temperature_2m")
    precipitation_probability: list[int | None] | None = Field(
        default=None, alias="precipitation_probability"
    )
    weather_code: list[int | None] | None = Field(default=None, alias="weather_code")
    wind_speed_10m: list[float | None] | None = Field(default=None, alias="wind_speed_10m")
    source: SourceInfo


class PointOfInterest(ProviderModel):
    """A provider-sourced place of interest."""

    provider_id: str
    name: str
    latitude: float
    longitude: float
    categories: list[str] = Field(default_factory=list)
    distance_meters: float | None = None
    source: SourceInfo


class RouteResult(ProviderModel):
    """A calculated route and its provider-supplied geometry."""

    distance_meters: float
    duration_seconds: float
    geometry: dict[str, Any] | None = None
    source: SourceInfo


class FlightState(ProviderModel):
    """A live aircraft state returned by a tracking provider."""

    icao24: str
    callsign: str | None = None
    origin_country: str | None = None
    last_contact: datetime | None = None
    longitude: float | None = None
    latitude: float | None = None
    barometric_altitude_meters: float | None = None
    on_ground: bool | None = None
    velocity_mps: float | None = None
    true_track_degrees: float | None = None
    vertical_rate_mps: float | None = None
    source: SourceInfo


class CountryInfo(ProviderModel):
    """A subset of country reference data."""

    common_name: str
    official_name: str | None = None
    country_code: str
    capital: list[str] = Field(default_factory=list)
    currencies: dict[str, Any] = Field(default_factory=dict)
    languages: dict[str, str] = Field(default_factory=dict)
    region: str | None = None
    subregion: str | None = None
    population: int | None = None
    source: SourceInfo


class PublicHoliday(ProviderModel):
    """A public holiday record for a country and year."""

    date: date
    local_name: str | None = Field(default=None, alias="localName")
    name: str | None = None
    country_code: str = Field(alias="countryCode")
    global_holiday: bool = Field(alias="global")
    counties: list[str] | None = None
    types: list[str] = Field(default_factory=list)
    source: SourceInfo


class ChatMessage(ProviderModel):
    """Chat message input for an LLM provider."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    name: str | None = None


class ToolCall(ProviderModel):
    """Normalized LLM tool call."""

    id: str
    name: str
    arguments_json: str


class TokenUsage(ProviderModel):
    """Token counts returned by a language model when available."""

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


class ChatCompletion(ProviderModel):
    """LLM output; tool execution stays in the application service layer."""

    content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    model: str
    source: SourceInfo
    usage: TokenUsage | None = None


class FlightAirport(ProviderModel):
    """Airport identity and provider-supplied local departure/arrival time."""

    name: str
    code: str | None = Field(default=None, alias="id")
    time: str | None = None


class FlightSegment(ProviderModel):
    """One provider-sourced segment in a flight search result."""

    departure_airport: FlightAirport
    arrival_airport: FlightAirport
    duration_minutes: int | None = Field(default=None, alias="duration")
    airline: str | None = None
    flight_number: str | None = None
    airplane: str | None = None
    travel_class: str | None = None


class FlightPriceOption(ProviderModel):
    """One search-result fare, never a booking or availability guarantee."""

    price: int
    flights: list[FlightSegment]
    total_duration_minutes: int | None = Field(default=None, alias="total_duration")
    trip_type: str | None = Field(default=None, alias="type")
    extensions: list[str] = Field(default_factory=list)


class FlightPriceDiscovery(ProviderModel):
    """Search-result price data; not a fare guarantee or ticket booking."""

    retrieved_at: datetime
    currency: str
    best_flights: list[FlightPriceOption] = Field(default_factory=list)
    other_flights: list[FlightPriceOption] = Field(default_factory=list)
    source: SourceInfo


class HotelRateDiscovery(ProviderModel):
    """Sandbox/live supplier rates; not a reservation or booking confirmation."""

    retrieved_at: datetime
    data: dict[str, Any]
    source: SourceInfo
