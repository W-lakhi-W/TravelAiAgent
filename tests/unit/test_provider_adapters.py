"""Contract tests for API-specific payload validation using HTTPX mock transport."""

from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from app.providers.cache import LocalRequestLimiter, MemoryCache
from app.providers.errors import ProviderUnavailable, ProviderValidationError
from app.providers.groq import GroqProvider
from app.providers.nager_date import NagerDateProvider
from app.providers.nominatim import NominatimProvider
from app.providers.open_meteo import OpenMeteoProvider
from app.providers.open_trip_map import OpenTripMapProvider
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
                "hourly": {
                    "time": ["2026-01-01T00:00"],
                    "temperature_2m": [20],
                    "apparent_temperature": [19],
                    "precipitation_probability": [15],
                    "precipitation": [0.1],
                    "wind_speed_10m": [5],
                    "weather_code": [1],
                },
                "daily": {
                    "time": ["2026-01-01"],
                    "temperature_2m_max": [24],
                    "temperature_2m_min": [12],
                    "precipitation_sum": [1.2],
                    "wind_speed_10m_max": [10],
                    "weather_code": [1],
                },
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
    assert forecast.apparent_temperature == [19.0]
    assert forecast.precipitation == [0.1]
    assert forecast.daily_time == ["2026-01-01"]
    assert forecast.temperature_2m_max == [24.0]
    assert forecast.source.commercial_use == "restricted"


@pytest.mark.asyncio
async def test_nager_date_validates_current_holiday_response() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "date": "2026-12-25",
                    "name": "Example Holiday",
                    "countryCode": "US",
                    "nationalHoliday": True,
                    "subdivisionCodes": None,
                    "holidayTypes": ["Public"],
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = NagerDateProvider(client, base_url="https://holidays.example")
        holidays = await provider.public_holidays("US", 2026)

    assert holidays[0].date == date(2026, 12, 25)
    assert holidays[0].global_holiday is True
    assert holidays[0].national_holiday is True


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


class RecordingLimiter:
    def __init__(self):
        self.calls = []

    async def wait(self, key, minimum_interval, quota_windows=()):
        self.calls.append((key, minimum_interval, quota_windows))


@pytest.mark.asyncio
async def test_nominatim_forward_reverse_user_agent_and_global_pacing():
    requests = []
    limiter = RecordingLimiter()

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json=[
                    {
                        "place_id": 3,
                        "display_name": "Paris, France",
                        "lat": "48.85",
                        "lon": "2.35",
                        "address": {"country_code": "fr"},
                    }
                ],
            )
        return httpx.Response(
            200,
            json={
                "place_id": 3,
                "display_name": "Paris, France",
                "lat": "48.85",
                "lon": "2.35",
                "address": {"country_code": "fr"},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = NominatimProvider(
            client,
            base_url="https://nominatim.example",
            contact="ops@example.test",
            user_agent="TestTravel/1.0",
            cache=MemoryCache(),
            limiter=limiter,
        )
        found = await provider.search(" Paris ")
        reverse = await provider.reverse(48.85, 2.35)
        cached = await provider.search("Paris")

    assert found[0].latitude == 48.85
    assert reverse is not None and reverse.name == "Paris, France"
    assert cached == found
    assert len(requests) == 2
    assert requests[0].headers["User-Agent"] == "TestTravel/1.0 (ops@example.test)"
    assert all(call[0] == "nominatim-public" and call[1] == 1 for call in limiter.calls)


@pytest.mark.asyncio
async def test_nominatim_rejects_invalid_coordinates_without_network():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200))
    ) as client:
        provider = NominatimProvider(client, base_url="https://nominatim.example", contact=None)
        with pytest.raises(ProviderValidationError):
            await provider.reverse(91, 0)


@pytest.mark.asyncio
async def test_opentripmap_normalizes_nearby_and_optional_place_details():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.params["apikey"] == "test-secret-key"
        if "/radius" in request.url.path:
            return httpx.Response(
                200,
                json=[
                    {
                        "xid": "poi123",
                        "name": "Museum",
                        "kinds": "museums,cultural",
                        "dist": 250,
                        "point": {"lat": 48.85, "lon": 2.35},
                    }
                ],
            )
        return httpx.Response(
            200,
            json={
                "xid": "poi123",
                "name": "Museum",
                "otm": "https://opentripmap.com/en/card/poi123",
                "preview": {"source": "https://images.example/museum.jpg"},
                "wikipedia_extracts": {"text": "A museum description."},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenTripMapProvider(
            client,
            base_url="https://api.opentripmap.example/0.1",
            api_key="test-secret-key",
            non_commercial_use=True,
            cache=MemoryCache(),
            limiter=RecordingLimiter(),
        )
        places = await provider.nearby(48.85, 2.35, radius_meters=500, limit=5)
        details = await provider.details("poi123")

    assert places[0].provider_id == "poi123"
    assert places[0].categories == ["museums", "cultural"]
    assert details is not None and details.description == "A museum description."
    assert details.image_url == "https://images.example/museum.jpg"
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_opentripmap_distinguishes_missing_details_and_requires_key():
    async def missing(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(missing)) as client:
        provider = OpenTripMapProvider(
            client,
            base_url="https://api.opentripmap.example/0.1",
            api_key="x",
            non_commercial_use=True,
        )
        assert await provider.details("missing1") is None
        unconfigured = OpenTripMapProvider(
            client,
            base_url="https://api.opentripmap.example/0.1",
            api_key=None,
            non_commercial_use=True,
        )
        with pytest.raises(ProviderUnavailable):
            await unconfigured.details("poi123")
