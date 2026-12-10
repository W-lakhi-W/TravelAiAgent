"""Pydantic result models shared by live providers and mock implementations."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

CurrencyCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class ProviderModel(BaseModel):
    """Base for normalized provider data."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class SourceInfo(ProviderModel):
    """Origin and usage information attached to returned data."""

    provider: str
    attribution: str | None = None
    license: str | None = None
    commercial_use: Literal["allowed", "restricted", "check_terms"] = "check_terms"


class ProviderResult[T](ProviderModel):
    """Normalized envelope returned by domain services."""

    provider: str
    request_id: str | None = None
    retrieved_at: AwareDatetime
    data: T
    currency: CurrencyCode | None = None
    source: SourceInfo
    warnings: list[str] = Field(default_factory=list)

    @field_validator("retrieved_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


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
    apparent_temperature: list[float | None] | None = None
    precipitation_probability: list[int | None] | None = Field(
        default=None, alias="precipitation_probability"
    )
    precipitation: list[float | None] | None = None
    weather_code: list[int | None] | None = Field(default=None, alias="weather_code")
    wind_speed_10m: list[float | None] | None = Field(default=None, alias="wind_speed_10m")
    daily_time: list[str] = Field(default_factory=list)
    temperature_2m_max: list[float | None] | None = None
    temperature_2m_min: list[float | None] | None = None
    precipitation_sum: list[float | None] | None = None
    wind_speed_10m_max: list[float | None] | None = None
    daily_weather_code: list[int | None] | None = None
    hourly_units: dict[str, str] = Field(default_factory=dict)
    daily_units: dict[str, str] = Field(default_factory=dict)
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
    """Normalized Nager.Date v4 holiday record."""

    date: date
    name: str
    country_code: str = Field(alias="countryCode")
    national_holiday: bool = Field(alias="nationalHoliday")
    subdivision_codes: list[str] | None = Field(default=None, alias="subdivisionCodes")
    holiday_types: list[str] = Field(default_factory=list, alias="holidayTypes")
    source: SourceInfo

    @property
    def global_holiday(self) -> bool:
        """Compatibility alias for older callers; v4 uses nationalHoliday."""
        return self.national_holiday


class AttractionDetails(ProviderModel):
    """Provider-neutral details for one point of interest."""

    provider_id: str
    name: str | None = None
    description: str | None = None
    url: str | None = None
    image_url: str | None = None
    source: SourceInfo


class ToolCall(ProviderModel):
    """Normalized LLM tool call."""

    id: str
    name: str
    arguments_json: str


class ChatMessage(ProviderModel):
    """Chat message, including the provider's assistant-tool-result protocol."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)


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

    price: Decimal = Field(ge=0)
    flights: list[FlightSegment]
    total_duration_minutes: int | None = Field(default=None, alias="total_duration")
    trip_type: str | None = Field(default=None, alias="type")
    extensions: list[str] = Field(default_factory=list)


class FlightPriceDiscovery(ProviderModel):
    """Search-result price data; not a fare guarantee or ticket booking."""

    retrieved_at: AwareDatetime
    currency: CurrencyCode
    best_flights: list[FlightPriceOption] = Field(default_factory=list)
    other_flights: list[FlightPriceOption] = Field(default_factory=list)
    source: SourceInfo


class HotelRateDiscovery(ProviderModel):
    """Sandbox/live supplier rates; not a reservation or booking confirmation."""

    retrieved_at: AwareDatetime
    currency: CurrencyCode
    data: dict[str, Any]
    source: SourceInfo


class HotelCancellationPolicy(ProviderModel):
    """One provider-supplied cancellation penalty, when available."""

    cancel_at: AwareDatetime | None = None
    local_deadline: str | None = None
    timezone: str | None = None
    amount: Decimal | None = Field(default=None, ge=0)
    currency: CurrencyCode | None = None
    penalty_type: str | None = None


class HotelTaxOrFee(ProviderModel):
    """A disclosed tax or fee with the provider's inclusion status."""

    included: bool | None = None
    description: str | None = None
    amount: Decimal | None = Field(default=None, ge=0)
    currency: CurrencyCode | None = None


class HotelOccupancyRate(ProviderModel):
    """Rate detail attached to an individual room occupancy."""

    rate_id: str | None = None
    occupancy_number: int | None = None
    total_price: Decimal | None = Field(default=None, ge=0)
    currency: CurrencyCode | None = None
    taxes_and_fees: list[HotelTaxOrFee] | None = None
    cancellation_policies: list[HotelCancellationPolicy] | None = None
    refundable: bool | None = None


class HotelRoomRate(ProviderModel):
    """One LiteAPI offer/rate group for the requested room occupancy."""

    room_id: str | None = None
    mapped_room_id: str | None = None
    room_name: str | None = None
    offer_id: str | None = None
    verification_offer_id: str | None = None
    board_name: str | None = None
    total_price: Decimal | None = Field(default=None, ge=0)
    currency: CurrencyCode | None = None
    taxes_and_fees: list[HotelTaxOrFee] | None = None
    cancellation_policies: list[HotelCancellationPolicy] | None = None
    refundable: bool | None = None
    payment_types: list[str] | None = None
    expires_at: AwareDatetime | None = None
    is_expired: bool | None = None
    occupancy_rates: list[HotelOccupancyRate] = Field(default_factory=list)


class HotelOffer(ProviderModel):
    """Hotel content and rates returned by a search; not a reservation."""

    hotel_id: str
    provider: str
    hotel_name: str | None = None
    address: str | None = None
    city: str | None = None
    country: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    star_rating: float | None = None
    guest_rating: float | None = None
    review_count: int | None = None
    images: list[str] | None = None
    amenities: list[str] | None = None
    rates: list[HotelRoomRate] = Field(default_factory=list)


class HotelSearchResult(ProviderModel):
    """Normalized hotel rates with explicit source mode and freshness."""

    provider: str
    source_mode: Literal["sandbox", "live", "mock"]
    retrieved_at: AwareDatetime
    hotels: list[HotelOffer] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FlightSearchSegment(ProviderModel):
    """Provider-neutral segment information returned with an offer."""

    departure_airport_code: str | None = None
    departure_airport_name: str | None = None
    departure_at: AwareDatetime
    arrival_airport_code: str | None = None
    arrival_airport_name: str | None = None
    arrival_at: AwareDatetime
    marketing_carrier: str | None = None
    operating_carrier: str | None = None
    flight_number: str | None = None
    cabin_class: str | None = None


class FlightOffer(ProviderModel):
    """A retrieved flight offer; not a booking or guarantee of continuing validity."""

    offer_id: str
    verification_offer_id: str | None = None
    provider: str
    source_mode: Literal["sandbox", "live", "estimate"]
    price: Decimal = Field(ge=0)
    currency: CurrencyCode
    total_duration_seconds: int | None = Field(default=None, ge=0)
    number_of_stops: int | None = Field(default=None, ge=0)
    airline: str | None = None
    segments: list[FlightSearchSegment] = Field(default_factory=list)
    cabin_class: str | None = None
    baggage_allowance: list[dict[str, Any]] = Field(default_factory=list)
    fare_conditions: dict[str, Any] = Field(default_factory=dict)
    expires_at: AwareDatetime | None = None
    is_expired: bool | None = None
    payment_requirements: dict[str, Any] = Field(default_factory=dict)


class FlightSearchResult(ProviderModel):
    """Normalized flight offer search results."""

    provider: str
    source_mode: Literal["sandbox", "live", "mock", "estimate"]
    retrieved_at: AwareDatetime
    offers: list[FlightOffer] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
