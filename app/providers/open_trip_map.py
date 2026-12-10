"""OpenTripMap point-of-interest adapter."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderNotFoundError, ProviderUnavailable, ProviderValidationError
from app.providers.http import JsonProvider
from app.providers.schemas import AttractionDetails, PointOfInterest, SourceInfo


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


class _DetailsText(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str | None = None
    html: str | None = None


class _DetailsInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    descr: str | None = None


class _DetailsPreview(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: str | None = None


class _PlaceDetails(BaseModel):
    model_config = ConfigDict(extra="ignore")

    xid: str
    name: str | None = None
    otm: str | None = None
    preview: _DetailsPreview | None = None
    wikipedia_extracts: _DetailsText | None = None
    info: _DetailsInfo | None = None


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
        if (
            not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
            or not 1 <= radius_meters <= 100_000
            or not 1 <= limit <= 500
        ):
            raise ProviderValidationError("opentripmap", "Invalid coordinates or search limits")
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

    async def details(self, provider_id: str) -> AttractionDetails | None:
        """Fetch optional POI details by the provider's XID identifier."""
        if not self.api_key:
            raise ProviderUnavailable("opentripmap", "OpenTripMap API key is not configured")
        if not self.non_commercial_use:
            raise ProviderUnavailable(
                "opentripmap",
                "OpenTripMap's free plan is non-commercial; configure a licensed provider",
            )
        if not provider_id or len(provider_id) > 80 or not provider_id.isalnum():
            raise ProviderValidationError("opentripmap", "Invalid place identifier")
        try:
            payload = await self.request_json(
                "GET",
                f"{self.base_url}/en/places/xid/{provider_id}",
                params={"apikey": self.api_key},
                cache_ttl=self.cache_ttl,
                limiter_key="opentripmap-free",
                minimum_interval=0.1,
                quota_windows=((10, 1), (5000, 86400)),
            )
        except ProviderNotFoundError:
            return None
        record = self.validate(payload, _PlaceDetails)
        extract = record.wikipedia_extracts
        description = (extract.text if extract else None) or (
            record.info.descr if record.info else None
        )
        source = SourceInfo(
            provider="opentripmap",
            attribution="OpenTripMap; underlying OpenStreetMap and Wikidata contributors",
            license="ODbL and source-specific licenses; verify per record",
            commercial_use="restricted",
        )
        return AttractionDetails(
            provider_id=record.xid,
            name=record.name,
            description=description,
            url=record.otm,
            image_url=record.preview.source if record.preview else None,
            source=source,
        )
