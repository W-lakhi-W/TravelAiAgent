"""Optional LiteAPI hotel-rate sandbox adapter (search only)."""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderUnavailable
from app.providers.http import JsonProvider
from app.providers.schemas import HotelRateDiscovery, SourceInfo


class _LiteRatesResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: dict[str, Any]


class LiteApiSandboxProvider(JsonProvider):
    """Search LiteAPI sandbox rates; this adapter does not prebook or book rooms."""

    def __init__(self, *args: Any, base_url: str, api_key: str | None, **kwargs: Any) -> None:
        super().__init__("liteapi_sandbox", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def rates(
        self,
        hotel_ids: list[str],
        *,
        checkin: str,
        checkout: str,
        guest_nationality: str,
        currency: str = "USD",
        adults: int = 1,
    ) -> HotelRateDiscovery:
        """Search sandbox inventory for explicit hotel IDs and stay dates."""
        if not self.api_key:
            raise ProviderUnavailable("liteapi_sandbox", "LiteAPI sandbox key is not configured")
        payload = await self.request_json(
            "POST",
            f"{self.base_url}/hotels/rates",
            body={
                "hotelIds": hotel_ids,
                "occupancies": [{"adults": adults}],
                "currency": currency,
                "guestNationality": guest_nationality,
                "checkin": checkin,
                "checkout": checkout,
            },
            headers={"X-API-Key": self.api_key},
            retry_post=True,
        )
        response = self.validate(payload, _LiteRatesResponse)
        return HotelRateDiscovery(
            retrieved_at=datetime.now(UTC),
            data=response.data,
            source=SourceInfo(
                provider="liteapi_sandbox",
                commercial_use="check_terms",
            ),
        )
