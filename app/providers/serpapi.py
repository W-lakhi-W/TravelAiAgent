"""Optional SerpApi Google Flights discovery adapter."""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.providers.errors import ProviderUnavailable
from app.providers.http import JsonProvider
from app.providers.schemas import FlightPriceDiscovery, FlightPriceOption, SourceInfo


class _SerpApiFlights(BaseModel):
    model_config = ConfigDict(extra="ignore")

    best_flights: list[FlightPriceOption] = Field(default_factory=list)
    other_flights: list[FlightPriceOption] = Field(default_factory=list)
    error: str | None = None


class SerpApiFlightsProvider(JsonProvider):
    """Discover search-result fares; SerpApi is optional and may require a paid plan."""

    def __init__(self, *args: Any, endpoint: str, api_key: str | None, **kwargs: Any) -> None:
        super().__init__("serpapi", *args, **kwargs)
        self.endpoint = endpoint
        self.api_key = api_key

    async def search(
        self,
        departure_id: str,
        arrival_id: str,
        outbound_date: str,
        *,
        return_date: str | None = None,
        currency: str = "USD",
        adults: int = 1,
    ) -> FlightPriceDiscovery:
        """Fetch current Google Flights search results without implying availability."""
        if not self.api_key:
            raise ProviderUnavailable("serpapi", "SerpApi key is not configured")
        params: dict[str, Any] = {
            "engine": "google_flights",
            "departure_id": departure_id,
            "arrival_id": arrival_id,
            "outbound_date": outbound_date,
            "currency": currency,
            "adults": adults,
            "api_key": self.api_key,
        }
        if return_date:
            params["return_date"] = return_date
        payload = await self.request_json("GET", self.endpoint, params=params)
        response = self.validate(payload, _SerpApiFlights)
        if response.error:
            raise ProviderUnavailable("serpapi", "SerpApi could not complete the flight search")
        return FlightPriceDiscovery(
            retrieved_at=datetime.now(UTC),
            currency=currency,
            best_flights=response.best_flights,
            other_flights=response.other_flights,
            source=SourceInfo(
                provider="serpapi_google_flights",
                attribution="Search results provided by SerpApi and Google Flights",
                commercial_use="check_terms",
            ),
        )
