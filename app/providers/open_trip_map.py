"""OpenTripMap point-of-interest adapter."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderUnavailable
from app.providers.http import JsonProvider
from app.providers.schemas import PointOfInterest, SourceInfo


class _PlacePoint(BaseModel):
    model_config = ConfigDict(extra="ignore")

    lat: float
    lon: float


class _PlaceResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    xid: str
    name: str = ""
    kinds: str = ""
    dist: float | None = None
    point: _PlacePoint


class OpenTripMapProvider(JsonProvider):
    """Search OpenTripMap; its free plan is for non-commercial use."""

    def __init__(
        self,
        *args: Any,
        base_url: str,
        api_key: str | None,
        non_commercial_use: bool,
        cache_ttl: int = 86400,
        **kwargs: Any,
    ) -> None:
        super().__init__("opentripmap", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.non_commercial_use = non_commercial_use
        self.cache_ttl = cache_ttl

    async def nearby(
        self, latitude: float, longitude: float, *, radius_meters: int = 1000, limit: int = 50
    ) -> list[PointOfInterest]:
        """Search nearby points of interest using the documented radius endpoint."""
        if not self.api_key:
            raise ProviderUnavailable("opentripmap", "OpenTripMap API key is not configured")
        if not self.non_commercial_use:
            raise ProviderUnavailable(
                "opentripmap",
                "OpenTripMap's free plan is non-commercial; configure a licensed provider",
            )
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/en/places/radius",
            params={
                "radius": min(max(radius_meters, 1), 100_000),
                "lon": longitude,
                "lat": latitude,
                "limit": min(max(limit, 1), 500),
                "apikey": self.api_key,
            },
            cache_ttl=self.cache_ttl,
            limiter_key="opentripmap-free",
            minimum_interval=0.1,
            quota_windows=((10, 1), (5000, 86400)),
        )
        records = self.validate(payload, list[_PlaceResult])
        source = SourceInfo(
            provider="opentripmap",
            attribution="OpenTripMap; underlying OpenStreetMap and Wikidata contributors",
            license="ODbL and source-specific licenses; verify per record",
            commercial_use="restricted",
        )
        return [
            PointOfInterest(
                provider_id=place.xid,
                name=place.name,
                latitude=place.point.lat,
                longitude=place.point.lon,
                categories=[item for item in place.kinds.split(",") if item],
                distance_meters=place.dist,
                source=source,
            )
            for place in records
            if place.name
        ]
