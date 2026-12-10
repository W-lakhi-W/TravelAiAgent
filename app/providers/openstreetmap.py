"""OpenStreetMap Overpass adapter for named nearby map features."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.providers.http import JsonProvider
from app.providers.schemas import PointOfInterest, SourceInfo


class _OverpassElement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    id: int
    lat: float | None = None
    lon: float | None = None
    center: dict[str, float] | None = None
    tags: dict[str, str] = Field(default_factory=dict)


class _OverpassResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    elements: list[_OverpassElement]


class OpenStreetMapProvider(JsonProvider):
    """Read nearby named features from Overpass; map tile serving is not proxied."""

    def __init__(self, *args: Any, endpoint: str, cache_ttl: int = 86400, **kwargs: Any) -> None:
        super().__init__("openstreetmap", *args, **kwargs)
        self.endpoint = endpoint
        self.cache_ttl = cache_ttl

    async def nearby_features(
        self, latitude: float, longitude: float, *, radius_meters: int = 1000
    ) -> list[PointOfInterest]:
        """Query named OpenStreetMap features in a bounded radius."""
        radius = min(max(radius_meters, 1), 10_000)
        query = (
            "[out:json][timeout:15];("
            f"node(around:{radius},{latitude},{longitude})[name];"
            f"way(around:{radius},{latitude},{longitude})[name];"
            f"relation(around:{radius},{latitude},{longitude})[name];"
            ");out center 100;"
        )
        payload = await self.request_json(
            "GET",
            self.endpoint,
            params={"data": query},
            headers={"User-Agent": "TravelAIBackend/0.1"},
            cache_ttl=self.cache_ttl,
        )
        response = self.validate(payload, _OverpassResponse)
        source = SourceInfo(
            provider="openstreetmap",
            attribution="© OpenStreetMap contributors",
            license="ODbL",
            commercial_use="check_terms",
        )
        places: list[PointOfInterest] = []
        for element in response.elements:
            point = element.center or {"lat": element.lat, "lon": element.lon}
            name = element.tags.get("name")
            lat, lon = point.get("lat"), point.get("lon")
            if not name or lat is None or lon is None:
                continue
            categories = [
                value
                for key, value in element.tags.items()
                if key in {"tourism", "historic", "amenity", "leisure"}
            ]
            places.append(
                PointOfInterest(
                    provider_id=f"{element.type}/{element.id}",
                    name=name,
                    latitude=lat,
                    longitude=lon,
                    categories=categories,
                    source=source,
                )
            )
        return places
