"""Provider selection, domain services, and HTTP safety tests."""

from datetime import UTC, datetime

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.providers.cache import LocalRequestLimiter, MemoryCache
from app.providers.errors import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.providers.http import JsonProvider
from app.providers.mocks import MockFlightPriceProvider, MockProviders
from app.providers.registry import build_provider_registry
from app.providers.schemas import ProviderResult
from app.services.provider_search import (
    FlightSearchInput,
    ForecastInput,
    GeocodingInput,
    GeocodingService,
    WeatherService,
)


def _registry(settings: Settings, client: httpx.AsyncClient):
    return build_provider_registry(
        settings, client, cache=MemoryCache(), limiter=LocalRequestLimiter()
    )


@pytest.mark.asyncio
async def test_domain_providers_default_to_offline_mocks():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200))
    ) as client:
        registry = _registry(Settings(_env_file=None), client)
    assert isinstance(registry.flights, MockFlightPriceProvider)
    assert isinstance(registry.weather, MockProviders)
    result = await WeatherService(registry.weather, provider_name="mock").forecast(
        ForecastInput(latitude=0, longitude=0)
    )
    assert result.data is None
    assert result.provider == "mock"
    assert result.warnings


@pytest.mark.asyncio
async def test_selected_provider_requires_credentials_and_unknown_names_are_rejected():
    settings = Settings(_env_file=None, flight_provider="serpapi")
    async with httpx.AsyncClient() as client:
        with pytest.raises(ProviderConfigurationError):
            _registry(settings, client)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, weather_provider="made_up")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_selecting_open_meteo_builds_only_requested_domain_adapter():
    settings = Settings(
        _env_file=None,
        weather_provider="open_meteo",
        provider_use_case="non_commercial",
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200))
    ) as client:
        registry = _registry(settings, client)
    assert registry.weather is registry.open_meteo
    assert isinstance(registry.flights, MockFlightPriceProvider)


@pytest.mark.asyncio
async def test_domain_services_return_typed_normalized_envelopes():
    class FakeGeocoder(MockProviders):
        async def search(self, query: str, *, limit: int = 5):
            return []

    result = await GeocodingService(FakeGeocoder(), provider_name="mock").search(
        GeocodingInput(query="  Kyoto ")
    )
    assert isinstance(result, ProviderResult)
    assert result.data == []
    assert result.source.provider == "mock"
    assert result.retrieved_at.tzinfo is not None


def test_search_inputs_reject_invalid_currency_dates_and_extra_fields():
    with pytest.raises(ValidationError):
        FlightSearchInput(
            departure_id="JFK", arrival_id="JFK", outbound_date="2027-01-01", currency="usd"
        )
    with pytest.raises(ValidationError):
        GeocodingInput(query="Paris", api_key="should not be accepted")


@pytest.mark.asyncio
async def test_http_client_classifies_timeout_authentication_and_server_failures():
    async def timeout_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("secret payload omitted")

    async def auth_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="sensitive provider body")

    async def server_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="sensitive provider body")

    for handler, expected in (
        (timeout_handler, ProviderTimeout),
        (auth_handler, ProviderAuthenticationError),
        (server_handler, ProviderUnavailable),
    ):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(expected) as error:
                await JsonProvider("unit", client, retries=0).request_json(
                    "GET", "https://provider.example/endpoint"
                )
            assert "sensitive provider body" not in str(error.value)


def test_provider_result_requires_aware_utc_timestamp():
    result = ProviderResult(
        provider="mock",
        retrieved_at=datetime(2026, 1, 1, tzinfo=UTC),
        data={"value": 1},
        source={"provider": "mock", "commercial_use": "allowed"},
    )
    assert result.retrieved_at.utcoffset().total_seconds() == 0
