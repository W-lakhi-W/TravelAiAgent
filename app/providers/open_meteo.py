"""Open-Meteo geocoding and forecast adapter."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.providers.errors import ProviderUnavailable, ProviderValidationError
from app.providers.http import JsonProvider
from app.providers.schemas import Forecast, Location, SourceInfo


class _GeoResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    latitude: float
    longitude: float
    country_code: str | None = None
    country: str | None = None
    admin1: str | None = None


class _GeoResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    results: list[_GeoResult] | None = None


class _HourlyVariables(BaseModel):
    model_config = ConfigDict(extra="ignore")

    time: list[str]
    temperature_2m: list[float | None]
    apparent_temperature: list[float | None] | None = None
    precipitation_probability: list[int | None] | None = None
    precipitation: list[float | None] | None = None
    weather_code: list[int | None] | None = None
    wind_speed_10m: list[float | None] | None = None


class _DailyVariables(BaseModel):
    model_config = ConfigDict(extra="ignore")

    time: list[str]
    temperature_2m_max: list[float | None] | None = None
    temperature_2m_min: list[float | None] | None = None
    precipitation_sum: list[float | None] | None = None
    wind_speed_10m_max: list[float | None] | None = None
    weather_code: list[int | None] | None = None


class _ForecastResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    latitude: float
    longitude: float
    timezone: str
    hourly: _HourlyVariables
    daily: _DailyVariables | None = None
    hourly_units: dict[str, str] = Field(default_factory=dict)
    daily_units: dict[str, str] = Field(default_factory=dict)


class OpenMeteoProvider(JsonProvider):
    """Access Open-Meteo APIs; the free API is restricted to non-commercial use."""

    def __init__(
        self,
        *args: Any,
        base_url: str,
        geocoding_base_url: str,
        api_key: str | None,
        non_commercial_use: bool,
        cache_ttl: int = 900,
        **kwargs: Any,
    ) -> None:
        super().__init__("open_meteo", *args, **kwargs)
        normalized_base = base_url.rstrip("/")
        self.base_url = normalized_base
        self.forecast_url = (
            normalized_base
            if normalized_base.endswith("/v1/forecast")
            else f"{normalized_base}/v1/forecast"
        )
        self.geocoding_base_url = geocoding_base_url.rstrip("/")
        self.api_key = api_key
        self.non_commercial_use = non_commercial_use
        self.cache_ttl = cache_ttl

    async def search_locations(self, query: str, *, count: int = 10) -> list[Location]:
        """Find locations via the Open-Meteo GeoNames-backed search API."""
        self._ensure_usage_allowed()
        payload = await self.request_json(
            "GET",
            f"{self.geocoding_base_url}/v1/search",
            params=self._with_key(
                {"name": query, "count": min(max(count, 1), 100), "language": "en"}
            ),
            cache_ttl=max(self.cache_ttl, 3600),
            limiter_key="open-meteo-free",
            minimum_interval=0.1,
            quota_windows=self._free_quotas(),
        )
        response = self.validate(payload, _GeoResponse)
        source = SourceInfo(
            provider="open_meteo_geocoding",
            attribution="Location data based on GeoNames; Open-Meteo geocoding API",
            license="CC BY 4.0",
            commercial_use=(
                "allowed"
                if self.api_key
                and "customer-geocoding-api.open-meteo.com" in self.geocoding_base_url
                else "restricted"
            ),
        )
        return [
            Location(
                name=item.name,
                latitude=item.latitude,
                longitude=item.longitude,
                country_code=item.country_code,
                country=item.country,
                region=item.admin1,
                source=source,
            )
            for item in (response.results or [])
        ]

    async def forecast(self, latitude: float, longitude: float, *, days: int = 7) -> Forecast:
        """Fetch a forecast (not an observation) for a coordinate."""
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180 or not 1 <= days <= 16:
            raise ProviderValidationError("open_meteo", "Invalid coordinates or forecast days")
        self._ensure_usage_allowed()
        payload = await self.request_json(
            "GET",
            self.forecast_url,
            params=self._with_key(
                {
                    "latitude": latitude,
                    "longitude": longitude,
                    "hourly": (
                        "temperature_2m,apparent_temperature,precipitation_probability,"
                        "precipitation,weather_code,wind_speed_10m"
                    ),
                    "daily": (
                        "temperature_2m_max,temperature_2m_min,precipitation_sum,"
                        "wind_speed_10m_max,weather_code"
                    ),
                    "temperature_unit": "celsius",
                    "wind_speed_unit": "kmh",
                    "precipitation_unit": "mm",
                    "forecast_days": days,
                    "timezone": "auto",
                }
            ),
            cache_ttl=self.cache_ttl,
            limiter_key="open-meteo-free",
            minimum_interval=0.1,
            quota_windows=self._free_quotas(),
        )
        response = self.validate(payload, _ForecastResponse)
        hourly = response.hourly
        daily = response.daily
        source = SourceInfo(
            provider="open_meteo",
            attribution="Weather data by Open-Meteo and contributing national weather services",
            license="CC BY 4.0",
            commercial_use=(
                "allowed"
                if self.api_key and "customer-api.open-meteo.com" in self.base_url
                else "restricted"
            ),
        )
        return Forecast(
            latitude=response.latitude,
            longitude=response.longitude,
            timezone=response.timezone,
            time=hourly.time,
            temperature_2m=hourly.temperature_2m,
            apparent_temperature=hourly.apparent_temperature,
            precipitation_probability=hourly.precipitation_probability,
            precipitation=hourly.precipitation,
            weather_code=hourly.weather_code,
            wind_speed_10m=hourly.wind_speed_10m,
            daily_time=daily.time if daily else [],
            temperature_2m_max=daily.temperature_2m_max if daily else None,
            temperature_2m_min=daily.temperature_2m_min if daily else None,
            precipitation_sum=daily.precipitation_sum if daily else None,
            wind_speed_10m_max=daily.wind_speed_10m_max if daily else None,
            daily_weather_code=daily.weather_code if daily else None,
            hourly_units=response.hourly_units,
            daily_units=response.daily_units,
            source=source,
        )

    def _with_key(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.api_key:
            params["apikey"] = self.api_key
        return params

    def _free_quotas(self) -> tuple[tuple[int, int], ...]:
        if self.api_key and "customer-api.open-meteo.com" in self.base_url:
            return ()
        return ((600, 60), (5000, 3600), (10000, 86400))

    def _ensure_usage_allowed(self) -> None:
        if not self.non_commercial_use and not (
            self.api_key and "customer-api.open-meteo.com" in self.base_url
        ):
            raise ProviderUnavailable(
                "open_meteo",
                "The public Open-Meteo API is non-commercial; configure a licensed endpoint",
            )
