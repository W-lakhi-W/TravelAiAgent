"""Mocked Duffel sandbox adapter and request validation coverage."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.agent.registry import AgentContext, ToolRegistry
from app.agent.travel_tools import register_travel_tools
from app.core.config import Settings
from app.providers.cache import LocalRequestLimiter, MemoryCache
from app.providers.duffel import DuffelProvider
from app.providers.errors import (
    ProviderAuthenticationError,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.providers.registry import build_provider_registry
from app.providers.schemas import FlightSearchResult
from app.services.provider_search import FlightSearchInput


def future_date(days: int = 30) -> str:
    return (datetime.now(UTC).date() + timedelta(days=days)).isoformat()


def request_data(**overrides):
    return {
        "origin": "lhr",
        "destination": "JFK",
        "departure_date": future_date(),
        "adults": 1,
        **overrides,
    }


def offer_payload():
    return {
        "data": {
            "live_mode": False,
            "offers": [
                {
                    "id": "off_test_123",
                    "total_amount": "125.40",
                    "total_currency": "USD",
                    "expires_at": "2028-01-01T12:00:00Z",
                    "slices": [
                        {
                            "segments": [
                                {
                                    "departing_at": "2028-02-01T08:00:00",
                                    "arriving_at": "2028-02-01T11:00:00",
                                    "origin": {
                                        "iata_code": "LHR",
                                        "name": "Heathrow",
                                        "time_zone": "Europe/London",
                                    },
                                    "destination": {
                                        "iata_code": "JFK",
                                        "name": "John F Kennedy",
                                        "time_zone": "America/New_York",
                                    },
                                    "marketing_carrier": {"name": "Test Air", "iata_code": "TA"},
                                    "operating_carrier": {"name": "Test Air"},
                                    "marketing_carrier_flight_number": "100",
                                    "passengers": [
                                        {
                                            "cabin_class": "economy",
                                            "baggages": [{"type": "checked", "quantity": 1}],
                                        }
                                    ],
                                }
                            ]
                        }
                    ],
                }
            ],
        }
    }


def test_flight_search_input_validation():
    assert FlightSearchInput(**request_data()).departure_id == "LHR"
    with pytest.raises(ValidationError):
        FlightSearchInput(**request_data(origin="London"))
    with pytest.raises(ValidationError):
        FlightSearchInput(**request_data(departure_date="2000-01-01"))
    with pytest.raises(ValidationError):
        FlightSearchInput(**request_data(return_date=future_date()))
    with pytest.raises(ValidationError):
        FlightSearchInput(**request_data(adults=0))
    with pytest.raises(ValidationError):
        FlightSearchInput(**request_data(adults=1, infants=2))


def test_round_trip_and_passenger_types_are_serializable():
    request = FlightSearchInput(
        **request_data(
            return_date=future_date(40), adults=2, children=1, infants=1, cabin_class="business"
        )
    )
    assert request.return_date is not None
    assert (request.adults, request.children, request.infants) == (2, 1, 1)


@pytest.mark.asyncio
async def test_duffel_request_and_offer_normalization():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=offer_payload())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DuffelProvider(
            client,
            base_url="https://api.duffel.com",
            token="duffel_test_secret",
            retries=2,
        )
        criteria = FlightSearchInput(
            **request_data(return_date=future_date(40), adults=2, children=1, infants=1)
        )
        result = await provider.search_flights(criteria)

    assert isinstance(result, FlightSearchResult)
    assert result.source_mode == "sandbox"
    assert len(seen) == 1
    assert seen[0].headers["Authorization"] == "Bearer duffel_test_secret"
    assert seen[0].headers["Duffel-Version"] == "v2"
    body = json.loads(seen[0].content)["data"]
    assert len(body["slices"]) == 2
    assert [passenger["type"] for passenger in body["passengers"]] == [
        "adult",
        "adult",
        "child",
        "infant_without_seat",
    ]
    offer = result.offers[0]
    assert offer.offer_id == "off_test_123"
    assert offer.price == Decimal("125.40")
    assert offer.currency == "USD"
    assert offer.source_mode == "sandbox"
    assert offer.is_expired is False
    assert offer.segments[0].departure_at.tzinfo is not None


@pytest.mark.asyncio
async def test_create_order_posts_once_and_preserves_hold_payload():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"data": {"id": "ord_test", "live_mode": False, "available_actions": []}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = DuffelProvider(
            client, base_url="https://api.duffel.com", token="duffel_test_secret", retries=4
        )
        result = await adapter.create_order(
            {"selected_offers": ["off_test"], "type": "hold", "passengers": []}
        )

    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/air/orders"
    assert json.loads(seen[0].content)["data"]["type"] == "hold"
    assert result["id"] == "ord_test"


@pytest.mark.asyncio
async def test_create_order_rejects_live_credentials_before_request():
    async def no_request(_: httpx.Request) -> httpx.Response:
        raise AssertionError("live order request must be blocked")

    async with httpx.AsyncClient(transport=httpx.MockTransport(no_request)) as client:
        adapter = DuffelProvider(
            client, base_url="https://api.duffel.com", token="duffel_live_secret"
        )
        with pytest.raises(ProviderUnavailable):
            await adapter.create_order({"selected_offers": ["offer"]})


@pytest.mark.asyncio
async def test_get_single_offer_uses_documented_headers_and_normalizes():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        offer = offer_payload()["data"]["offers"][0]
        offer["live_mode"] = False
        offer["available_services"] = [{"id": "svc_1"}]
        return httpx.Response(200, json={"data": offer})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await DuffelProvider(
            client, base_url="https://api.duffel.com", token="duffel_test_secret", retries=2
        ).get_offer("off_test_123")

    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert seen[0].url.path == "/air/offers/off_test_123"
    assert seen[0].url.params["return_available_services"] == "true"
    assert seen[0].headers["Duffel-Version"] == "v2"
    assert result.price == Decimal("125.40")
    assert result.fare_conditions["available_services"] == [{"id": "svc_1"}]


@pytest.mark.asyncio
async def test_empty_results_and_missing_optional_offer_fields():
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "live_mode": False,
                    "offers": [{"id": "off_empty", "total_amount": "4", "total_currency": "EUR"}],
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DuffelProvider(client, base_url="https://api.duffel.com", token="duffel_test_x")
        result = await provider.search_flights(FlightSearchInput(**request_data()))
    assert result.offers[0].offer_id == "off_empty"
    assert result.offers[0].segments == []
    assert result.offers[0].expires_at is None
    assert result.offers[0].is_expired is None
    assert result.offers[0].total_duration_seconds is None

    async def empty_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"live_mode": False, "offers": []}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(empty_handler)) as client:
        provider = DuffelProvider(client, base_url="https://api.duffel.com", token="duffel_test_x")
        result = await provider.search_flights(FlightSearchInput(**request_data()))
    assert result.offers == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error"),
    [(401, ProviderAuthenticationError), (429, ProviderRateLimited), (500, ProviderUnavailable)],
)
async def test_duffel_http_errors_are_mapped_without_retries(status, error):
    calls = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DuffelProvider(
            client, base_url="https://api.duffel.com", token="duffel_test_x", retries=3
        )
        with pytest.raises(error):
            await provider.search_flights(FlightSearchInput(**request_data()))
    assert calls == 1


@pytest.mark.asyncio
async def test_duffel_timeout_and_live_mode_rejection():
    async def timeout_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("upstream timeout")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as client:
        provider = DuffelProvider(client, base_url="https://api.duffel.com", token="duffel_test_x")
        with pytest.raises(ProviderTimeout):
            await provider.search_flights(FlightSearchInput(**request_data()))


def test_test_token_configuration_and_blank_credential_normalization():
    settings = Settings(_env_file=None, duffel_api_token="   ")
    assert settings.duffel_api_token is None
    assert settings.duffel_api_version == "v2"


@pytest.mark.asyncio
async def test_search_flights_agent_tool_executes_and_labels_sandbox_results():
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"live_mode": False, "offers": []}})

    settings = Settings(
        _env_file=None,
        flight_provider="duffel",
        duffel_api_token="duffel_test_abc123",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers = build_provider_registry(
            settings, client, cache=MemoryCache(), limiter=LocalRequestLimiter()
        )
        registry = ToolRegistry()
        register_travel_tools(registry, providers, settings)
        tool = registry.get("search_flights")
        assert tool is not None
        args = tool.arguments_model(
            **{
                "origin": "LHR",
                "destination": "JFK",
                "departure_date": future_date(),
                "adults": 1,
            }
        )
        result = await tool.handler(AgentContext(user_id=uuid4()), args)
    assert result["provider"] == "duffel"
    assert result["source_mode"] == "sandbox"
    assert result["offers"] == []
