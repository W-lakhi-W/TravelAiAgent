"""Contract tests for API-specific payload validation using HTTPX mock transport."""

from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from app.providers.cache import LocalRequestLimiter, MemoryCache
from app.providers.groq import GroqProvider
from app.providers.nager_date import NagerDateProvider
from app.providers.open_meteo import OpenMeteoProvider
from app.providers.schemas import ChatMessage
from app.providers.serpapi import SerpApiFlightsProvider


@pytest.mark.asyncio
async def test_open_meteo_normalizes_geocoding_and_forecast() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "Example",
                            "latitude": 12.5,
                            "longitude": 77.5,
                            "country_code": "IN",
                            "country": "Example Country",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "latitude": 12.5,
                "longitude": 77.5,
                "timezone": "UTC",
                "hourly": {"time": ["2026-01-01T00:00"], "temperature_2m": [20]},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenMeteoProvider(
            client,
            base_url="https://weather.example",
            geocoding_base_url="https://geocode.example",
            api_key=None,
            non_commercial_use=True,
            cache=MemoryCache(),
            limiter=LocalRequestLimiter(),
        )
        locations = await provider.search_locations("example")
        forecast = await provider.forecast(12.5, 77.5)

    assert locations[0].country_code == "IN"
    assert forecast.temperature_2m == [20.0]
    assert forecast.source.commercial_use == "restricted"


@pytest.mark.asyncio
async def test_nager_date_validates_current_holiday_response() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "date": "2026-12-25",
                    "localName": "Example Holiday",
                    "name": "Example Holiday",
                    "countryCode": "US",
                    "fixed": True,
                    "global": True,
                    "counties": None,
                    "launchYear": None,
                    "types": ["Public"],
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = NagerDateProvider(client, base_url="https://holidays.example/api/v4")
        holidays = await provider.public_holidays("US", 2026)

    assert holidays[0].date == date(2026, 12, 25)
    assert holidays[0].global_holiday is True


@pytest.mark.asyncio
async def test_groq_normalizes_tool_calls_without_executing_them() -> None:
    async def create(**kwargs):
        assert kwargs["model"] == "test-model"
        assert kwargs["tools"] == [{}]
        return SimpleNamespace(
            model="test-model",
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(
                                id="call-1",
                                function=SimpleNamespace(
                                    name="lookup_weather", arguments='{"city":"example"}'
                                ),
                            )
                        ],
                    )
                )
            ],
            usage=None,
        )

    sdk_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    provider = GroqProvider(sdk_client)
    completion = await provider.complete(
        [ChatMessage(role="user", content="weather?")], model="test-model", tools=[{}]
    )

    assert completion.tool_calls[0].name == "lookup_weather"
    assert completion.tool_calls[0].arguments_json == '{"city":"example"}'


@pytest.mark.asyncio
async def test_serpapi_flight_results_validate_price_and_segments() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "best_flights": [
                    {
                        "flights": [
                            {
                                "departure_airport": {
                                    "name": "Origin",
                                    "id": "ORG",
                                    "time": "2026-12-20 09:00",
                                },
                                "arrival_airport": {
                                    "name": "Destination",
                                    "id": "DST",
                                    "time": "2026-12-20 11:00",
                                },
                                "duration": 120,
                                "airline": "Example Airline",
                                "flight_number": "EA 100",
                            }
                        ],
                        "total_duration": 120,
                        "price": 500,
                        "type": "One way",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = SerpApiFlightsProvider(
            client,
            endpoint="https://serpapi.example/search.json",
            api_key="test-key",
        )
        results = await provider.search("ORG", "DST", "2026-12-20", currency="INR")

    assert results.currency == "INR"
    assert results.best_flights[0].price == 500
    assert results.best_flights[0].flights[0].flight_number == "EA 100"
