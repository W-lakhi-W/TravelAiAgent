"""User-triggered geocoding through Nominatim (not autocomplete)."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderUnavailable
from app.providers.http import JsonProvider
from app.providers.schemas import Location, SourceInfo


class _NominatimResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    place_id: int | str
    display_name: str
    lat: str
    lon: str
    type: str | None = None
    address: dict[str, Any] | None = None


class NominatimProvider(JsonProvider):
    """Nominatim adapter with an identifying User-Agent and conservative pacing."""

    def __init__(
        self, *args: Any, base_url: str, contact: str | None, cache_ttl: int = 86400, **kwargs: Any
    ) -> None:
        super().__init__("nominatim", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.contact = contact
        self.cache_ttl = cache_ttl

    async def search(self, query: str, *, limit: int = 5) -> list[Location]:
        """Search a complete user query; autocomplete is intentionally unsupported."""
        if not self.contact:
            raise ProviderUnavailable("nominatim", "Nominatim contact details are not configured")
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/search",
            params={
                "q": query,
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": min(max(limit, 1), 10),
            },
            headers={"User-Agent": f"TravelAIBackend/0.1 ({self.contact})"},
            cache_ttl=self.cache_ttl,
            limiter_key="nominatim-public",
            minimum_interval=1.0,
        )
        records = self.validate(payload, list[_NominatimResult])
        source = SourceInfo(
            provider="nominatim",
            attribution="© OpenStreetMap contributors",
            license="ODbL",
            commercial_use="check_terms",
        )
        return [
            Location(
                name=record.display_name,
                latitude=float(record.lat),
                longitude=float(record.lon),
                country_code=(record.address or {}).get("country_code"),
                source=source,
            )
            for record in records
        ]

    async def reverse(self, latitude: float, longitude: float) -> Location | None:
        """Reverse geocode a coordinate, honoring the shared one-request-per-second policy."""
        if not self.contact:
            raise ProviderUnavailable("nominatim", "Nominatim contact details are not configured")
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/reverse",
            params={"lat": latitude, "lon": longitude, "format": "jsonv2", "addressdetails": 1},
            headers={"User-Agent": f"TravelAIBackend/0.1 ({self.contact})"},
            cache_ttl=self.cache_ttl,
            limiter_key="nominatim-public",
            minimum_interval=1.0,
        )
        if not payload:
            return None
        record = self.validate(payload, _NominatimResult)
        return Location(
            name=record.display_name,
            latitude=float(record.lat),
            longitude=float(record.lon),
            country_code=(record.address or {}).get("country_code"),
            source=SourceInfo(
                provider="nominatim",
                attribution="© OpenStreetMap contributors",
                license="ODbL",
                commercial_use="check_terms",
            ),
        )
