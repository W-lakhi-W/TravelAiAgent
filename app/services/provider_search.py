"""Validated, provider-neutral search services for read-only travel discovery."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal

from pycountry import countries, currencies
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.providers.contracts import (
    AttractionsProvider,
    FlightProvider,
    GeocodingProvider,
    HolidaysProvider,
    HotelProvider,
    WeatherProvider,
)
from app.providers.schemas import (
    FlightPriceDiscovery,
    FlightSearchResult,
    Forecast,
    HotelRateDiscovery,
    HotelSearchResult,
    Location,
    PointOfInterest,
    ProviderResult,
    PublicHoliday,
    SourceInfo,
)


class SearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FlightSearchInput(SearchInput):
    departure_id: str = Field(
        validation_alias=AliasChoices("origin", "departure_id"), pattern=r"^[A-Za-z]{3}$"
    )
    arrival_id: str = Field(
        validation_alias=AliasChoices("destination", "arrival_id"), pattern=r"^[A-Za-z]{3}$"
    )
    outbound_date: date = Field(validation_alias=AliasChoices("departure_date", "outbound_date"))
    return_date: date | None = None
    currency: str = Field(default="USD", pattern=r"^[A-Za-z]{3}$")
    adults: int = Field(default=1, ge=1, le=9)
    children: int = Field(default=0, ge=0, le=8)
    infants: int = Field(default=0, ge=0, le=8)
    cabin_class: str = Field(
        default="economy", pattern=r"^(economy|premium_economy|business|first)$"
    )
    maximum_results: int = Field(default=20, ge=1, le=50)
    sort_by: Literal["lowest_price", "shortest_duration", "fewest_stops"] = "lowest_price"

    @field_validator("departure_id", "arrival_id", "currency", mode="before")
    @classmethod
    def uppercase_codes(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_route(self) -> "FlightSearchInput":
        if self.departure_id.casefold() == self.arrival_id.casefold():
            raise ValueError("Departure and arrival must differ")
        if self.outbound_date < datetime.now(UTC).date():
            raise ValueError("Departure date must not be in the past")
        if self.return_date and self.return_date <= self.outbound_date:
            raise ValueError("Return date must be after departure date")
        if self.return_date and self.return_date < datetime.now(UTC).date():
            raise ValueError("Return date must not be in the past")
        if self.adults + self.children + self.infants > 9:
            raise ValueError("Total passengers must not exceed 9")
        if self.infants > self.adults:
            raise ValueError("Infants without a seat cannot exceed the number of adults")
        return self

    @property
    def origin(self) -> str:
        return self.departure_id

    @property
    def destination(self) -> str:
        return self.arrival_id

    @property
    def departure_date(self) -> date:
        return self.outbound_date


class HotelOccupancy(BaseModel):
    """One room's adult count and the ages of each child in that room."""

    model_config = ConfigDict(extra="forbid")

    adults: int = Field(ge=1)
    children: list[int] = Field(default_factory=list)

    @field_validator("children")
    @classmethod
    def validate_child_ages(cls, value: list[int]) -> list[int]:
        if any(age < 0 or age > 17 for age in value):
            raise ValueError("Child ages must be between 0 and 17")
        return value


class HotelSearchInput(SearchInput):
    hotel_ids: list[str] | None = Field(default=None, min_length=1, max_length=5000)
    city_name: str | None = Field(default=None, min_length=1, max_length=100)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    place_id: str | None = Field(default=None, min_length=1, max_length=256)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    radius: int | None = Field(default=None, gt=0)
    iata_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    checkin: date = Field(validation_alias=AliasChoices("check_in_date", "checkin"))
    checkout: date = Field(validation_alias=AliasChoices("check_out_date", "checkout"))
    occupancies: list[HotelOccupancy] = Field(min_length=1)
    guest_nationality: str = Field(
        validation_alias=AliasChoices("guest_nationality", "guestNationality"),
        min_length=2,
        max_length=2,
    )
    currency: str = Field(default="USD", min_length=3, max_length=3)
    maximum_results: int = Field(default=20, ge=1, le=5000)
    star_ratings: list[float] | None = Field(default=None, max_length=9)
    facilities: list[int] | None = None
    refundable_rates_only: bool = False
    sort_by: Literal["lowest_price", "highest_guest_rating", "star_rating"] = "lowest_price"

    @field_validator("country_code", "guest_nationality", "currency", mode="before")
    @classmethod
    def uppercase_codes(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None

    @field_validator("country_code", "guest_nationality")
    @classmethod
    def validate_country_codes(cls, value: str | None) -> str | None:
        if value is not None and countries.get(alpha_2=value) is None:
            raise ValueError("Must be a valid ISO 3166-1 alpha-2 country code")
        return value

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        if currencies.get(alpha_3=value) is None:
            raise ValueError("Must be a supported ISO 4217 currency code")
        return value

    @field_validator("hotel_ids")
    @classmethod
    def validate_hotel_ids(cls, values: list[str] | None) -> list[str] | None:
        if values is not None:
            normalized = [hotel_id.strip() for hotel_id in values]
            if any(not hotel_id for hotel_id in normalized):
                raise ValueError("Hotel IDs must not be blank")
            if len(set(normalized)) != len(normalized):
                raise ValueError("Hotel IDs must be unique")
            return normalized
        return values

    @field_validator("city_name")
    @classmethod
    def trim_city_name(cls, value: str | None) -> str | None:
        return value.strip() if value else value

    @field_validator("star_ratings")
    @classmethod
    def validate_star_ratings(cls, values: list[float] | None) -> list[float] | None:
        if values is not None and any(
            rating < 1 or rating > 5 or rating * 2 != int(rating * 2) for rating in values
        ):
            raise ValueError("Star ratings must be half-star values between 1 and 5")
        return values

    @model_validator(mode="after")
    def validate_search(self) -> "HotelSearchInput":
        if self.checkout <= self.checkin:
            raise ValueError("Check-out must be after check-in")
        if self.checkin < datetime.now(UTC).date():
            raise ValueError("Check-in date must not be in the past")
        city_partial = self.city_name is not None or self.country_code is not None
        city_valid = self.city_name is not None and self.country_code is not None
        coords_partial = any(
            value is not None for value in (self.latitude, self.longitude, self.radius)
        )
        coords_valid = all(
            value is not None for value in (self.latitude, self.longitude, self.radius)
        )
        if city_partial and not city_valid:
            raise ValueError("City searches require both city_name and country_code")
        if coords_partial and not coords_valid:
            raise ValueError("Coordinate searches require latitude, longitude, and radius")
        methods = sum(
            (
                self.hotel_ids is not None,
                city_valid,
                self.place_id is not None,
                coords_valid,
                self.iata_code is not None,
            )
        )
        if methods != 1:
            raise ValueError("Supply exactly one supported hotel search location method")
        if self.facilities is not None and any(facility < 0 for facility in self.facilities):
            raise ValueError("Facility IDs must be non-negative integers")
        return self


class CoordinateInput(SearchInput):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class ForecastInput(CoordinateInput):
    days: int = Field(default=7, ge=1, le=16)


class GeocodingInput(SearchInput):
    query: str = Field(min_length=2, max_length=200)
    limit: int = Field(default=5, ge=1, le=40)

    @field_validator("query")
    @classmethod
    def trim_query(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Query must contain at least two characters")
        return value


class AttractionsInput(CoordinateInput):
    radius_meters: int = Field(default=1000, ge=1, le=100_000)
    limit: int = Field(default=50, ge=1, le=100)
    category: str | None = Field(default=None, min_length=1, max_length=80)


class HolidayInput(SearchInput):
    country_code: str = Field(pattern=r"^[A-Za-z]{2}$")
    year: int = Field(ge=1, le=9999)


def _source(provider: str, value: Any) -> SourceInfo:
    """Use a source supplied by the adapter; label empty mock data explicitly."""
    source = getattr(value, "source", None)
    if source is None and isinstance(value, list) and value:
        source = getattr(value[0], "source", None)
    return source or SourceInfo(
        provider=provider,
        commercial_use="allowed" if provider == "mock" else "check_terms",
    )


def _envelope(provider: str, data: Any, source: SourceInfo, *, currency: str | None = None):
    return ProviderResult(
        provider=provider,
        retrieved_at=datetime.now(UTC),
        data=data,
        currency=currency,
        source=source,
        warnings=["Mock provider selected; no live provider information was fetched."]
        if provider == "mock"
        else [],
    )


class FlightSearchService:
    def __init__(self, provider: FlightProvider, *, provider_name: str) -> None:
        self.provider = provider
        self.provider_name = provider_name

    async def search(
        self, request: FlightSearchInput
    ) -> ProviderResult[FlightPriceDiscovery] | FlightSearchResult:
        search_flights = getattr(self.provider, "search_flights", None)
        if search_flights is not None:
            result = await search_flights(request)
            if isinstance(result, FlightSearchResult):
                sort_keys = {
                    "lowest_price": lambda offer: (
                        offer.price,
                        offer.total_duration_seconds or 2**63,
                    ),
                    "shortest_duration": lambda offer: (
                        offer.total_duration_seconds is None,
                        offer.total_duration_seconds or 2**63,
                    ),
                    "fewest_stops": lambda offer: (
                        offer.number_of_stops is None,
                        offer.number_of_stops or 2**31,
                    ),
                }
                result.offers = sorted(result.offers, key=sort_keys[request.sort_by])[
                    : request.maximum_results
                ]
            return result
        result = await self.provider.search(
            request.departure_id,
            request.arrival_id,
            request.outbound_date.isoformat(),
            return_date=request.return_date.isoformat() if request.return_date else None,
            currency=request.currency,
            adults=request.adults,
        )
        warnings = ["Search results are estimates and are not a booking or fare guarantee."]
        return ProviderResult(
            provider=self.provider_name,
            retrieved_at=result.retrieved_at,
            data=result,
            currency=result.currency,
            source=result.source,
            warnings=warnings,
        )


class HotelSearchService:
    def __init__(self, provider: HotelProvider, *, provider_name: str) -> None:
        self.provider = provider
        self.provider_name = provider_name

    async def search(
        self, request: HotelSearchInput
    ) -> ProviderResult[HotelRateDiscovery] | HotelSearchResult:
        search_hotels = getattr(self.provider, "search_hotels", None)
        if search_hotels is not None:
            result = await search_hotels(request)
            sort_keys = {
                "lowest_price": lambda hotel: (
                    min(
                        (rate.total_price for rate in hotel.rates if rate.total_price is not None),
                        default=None,
                    )
                    is None,
                    min(
                        (rate.total_price for rate in hotel.rates if rate.total_price is not None),
                        default=Decimal("Infinity"),
                    ),
                ),
                "highest_guest_rating": lambda hotel: (
                    hotel.guest_rating is None,
                    -(hotel.guest_rating or 0),
                ),
                "star_rating": lambda hotel: (
                    hotel.star_rating is None,
                    -(hotel.star_rating or 0),
                ),
            }
            result.hotels = sorted(result.hotels, key=sort_keys[request.sort_by])[
                : request.maximum_results
            ]
            return result
        result = await self.provider.rates(
            request.hotel_ids or [],
            checkin=request.checkin.isoformat(),
            checkout=request.checkout.isoformat(),
            guest_nationality=request.guest_nationality,
            currency=request.currency,
            adults=request.occupancies[0].adults,
        )
        return ProviderResult(
            provider=self.provider_name,
            retrieved_at=result.retrieved_at,
            data=result,
            currency=result.currency,
            source=result.source,
            warnings=["Rates are provider results and are not a reservation or price guarantee."],
        )


class WeatherService:
    def __init__(self, provider: WeatherProvider, *, provider_name: str) -> None:
        self.provider = provider
        self.provider_name = provider_name

    async def forecast(self, request: ForecastInput) -> ProviderResult[Forecast | None]:
        result = await self.provider.forecast(
            request.latitude, request.longitude, days=request.days
        )
        return _envelope(self.provider_name, result, _source(self.provider_name, result))


class GeocodingService:
    def __init__(self, provider: GeocodingProvider, *, provider_name: str) -> None:
        self.provider = provider
        self.provider_name = provider_name

    async def search(self, request: GeocodingInput) -> ProviderResult[list[Location]]:
        result = await self.provider.search(request.query, limit=request.limit)
        return _envelope(self.provider_name, result, _source(self.provider_name, result))

    async def reverse(self, request: CoordinateInput) -> ProviderResult[Location | None]:
        result = await self.provider.reverse(request.latitude, request.longitude)
        return _envelope(self.provider_name, result, _source(self.provider_name, result))


class AttractionsService:
    def __init__(self, provider: AttractionsProvider, *, provider_name: str) -> None:
        self.provider = provider
        self.provider_name = provider_name

    async def nearby(self, request: AttractionsInput) -> ProviderResult[list[PointOfInterest]]:
        result = await self.provider.nearby(
            request.latitude,
            request.longitude,
            radius_meters=request.radius_meters,
            limit=request.limit,
        )
        if request.category:
            category = request.category.casefold()
            result = [
                place
                for place in result
                if any(category in item.casefold() for item in place.categories)
            ]
        return _envelope(self.provider_name, result, _source(self.provider_name, result))


class HolidayService:
    def __init__(self, provider: HolidaysProvider, *, provider_name: str) -> None:
        self.provider = provider
        self.provider_name = provider_name

    async def search(self, request: HolidayInput) -> ProviderResult[list[PublicHoliday]]:
        result = await self.provider.public_holidays(request.country_code.upper(), request.year)
        return _envelope(self.provider_name, result, _source(self.provider_name, result))
