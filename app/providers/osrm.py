"""OSRM route calculation adapter."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderUnavailable
from app.providers.http import JsonProvider
from app.providers.schemas import RouteResult, SourceInfo


class _OSRMRoute(BaseModel):
    model_config = ConfigDict(extra="ignore")

    distance: float
    duration: float
    geometry: dict[str, Any] | None = None


class _OSRMResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str
    routes: list[_OSRMRoute]


class OSRMProvider(JsonProvider):
    """Calculate routes; the public demo endpoint is best-effort and non-commercial."""

    def __init__(
        self,
        *args: Any,
        base_url: str,
        non_commercial_use: bool,
        cache_ttl: int = 3600,
        **kwargs: Any,
    ) -> None:
        super().__init__("osrm", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.non_commercial_use = non_commercial_use
        self.cache_ttl = cache_ttl

    async def route(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        *,
        profile: Literal["driving", "walking", "cycling"] = "driving",
    ) -> RouteResult | None:
        """Get a route for (latitude, longitude) coordinates."""
        if "router.project-osrm.org" in self.base_url and not self.non_commercial_use:
            raise ProviderUnavailable(
                "osrm", "The public OSRM demo server is not suitable for commercial production"
            )
        coordinates = f"{origin[1]},{origin[0]};{destination[1]},{destination[0]}"
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/route/v1/{profile}/{coordinates}",
            params={"overview": "full", "geometries": "geojson", "steps": "false"},
            cache_ttl=self.cache_ttl,
            limiter_key="osrm-demo",
            minimum_interval=1.0,
        )
        response = self.validate(payload, _OSRMResponse)
        if response.code != "Ok" or not response.routes:
            return None
        route = response.routes[0]
        return RouteResult(
            distance_meters=route.distance,
            duration_seconds=route.duration,
            geometry=route.geometry,
            source=SourceInfo(
                provider="osrm",
                attribution="© OpenStreetMap contributors; routing by OSRM",
                license="ODbL; OSRM BSD-2-Clause",
                commercial_use="check_terms",
            ),
        )
