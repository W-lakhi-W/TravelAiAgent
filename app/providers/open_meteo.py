"""Open-Meteo geocoding and forecast adapter."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderUnavailable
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


class _ForecastResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    latitude: float
    longitude: float
    timezone: str = "GMT"
    hourly: dict[str, Any]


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
        self.base_url = base_url.rstrip("/")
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
        self._ensure_usage_allowed()
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/v1/forecast",
            params=self._with_key(
                {
                    "latitude": latitude,
                    "longitude": longitude,
                    "hourly": (
                        "temperature_2m,precipitation_probability,weather_code,wind_speed_10m"
                    ),
                    "forecast_days": min(max(days, 1), 16),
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
            time=hourly.get("time", []),
            temperature_2m=hourly.get("temperature_2m", []),
            precipitation_probability=hourly.get("precipitation_probability"),
            weather_code=hourly.get("weather_code"),
            wind_speed_10m=hourly.get("wind_speed_10m"),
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
