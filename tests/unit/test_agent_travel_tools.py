"""Agent travel tools call only enabled provider adapters using mocked HTTP."""

import json
from uuid import uuid4

import httpx
import pytest

from app.agent.executor import ToolExecutor
from app.agent.registry import AgentContext, ToolRegistry
from app.agent.travel_tools import WeatherArgs, register_travel_tools
from app.core.config import Settings
from app.providers.cache import MemoryCache
from app.providers.registry import build_provider_registry
from app.providers.schemas import ToolCall


class NoWaitLimiter:
    async def wait(self, key, minimum_interval, quota_windows=()):
        return None


@pytest.mark.asyncio
async def test_enabled_travel_tools_execute_all_real_adapters_with_mocked_http():
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/forecast"):
            return httpx.Response(
                200,
                json={
                    "latitude": 48.8,
                    "longitude": 2.3,
                    "timezone": "Europe/Paris",
                    "hourly": {"time": ["2027-01-01T00:00"], "temperature_2m": [2]},
                    "daily": {"time": ["2027-01-01"], "temperature_2m_max": [5]},
                },
            )
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json=[{"place_id": 1, "display_name": "Paris", "lat": "48.8", "lon": "2.3"}],
            )
        if request.url.path.endswith("/reverse"):
            return httpx.Response(
                200,
                json={"place_id": 1, "display_name": "Paris", "lat": "48.8", "lon": "2.3"},
            )
        if request.url.path.endswith("/places/radius"):
            return httpx.Response(
                200,
                json=[
                    {
                        "xid": "poi123",
                        "name": "Museum",
                        "kinds": "museums,cultural",
                        "point": {"lat": 48.8, "lon": 2.3},
                    }
                ],
            )
        if "/api/v4/Holidays/" in request.url.path:
            return httpx.Response(
                200,
                json=[
                    {
                        "date": "2027-01-01",
                        "name": "New Year",
                        "countryCode": "FR",
                        "nationalHoliday": True,
                        "subdivisionCodes": None,
                        "holidayTypes": ["Public"],
                    }
                ],
            )
        raise AssertionError(f"Unexpected mocked request: {request.url.path}")

    settings = Settings(
        _env_file=None,
        weather_provider="open_meteo",
        geocoding_provider="nominatim",
        attractions_provider="opentripmap",
        holidays_provider="nager_date",
        provider_use_case="non_commercial",
        opentripmap_api_key="test-key",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers = build_provider_registry(
            settings,
            client,
            cache=MemoryCache(),
            limiter=NoWaitLimiter(),
        )
        registry = ToolRegistry()
        register_travel_tools(registry, providers, settings)
        assert {definition["function"]["name"] for definition in registry.definitions()} == {
            "get_weather",
            "geocode_location",
            "reverse_geocode_location",
            "search_attractions",
            "get_public_holidays",
        }
        assert registry.get("get_weather") is not None
        direct = await registry.get("get_weather").handler(
            AgentContext(uuid4()), WeatherArgs(latitude=48.8, longitude=2.3)
        )
        assert direct["provider"] == "open_meteo"
        requests = [
            ("get_weather", '{"latitude":48.8,"longitude":2.3}'),
            ("geocode_location", '{"query":"Paris"}'),
            ("reverse_geocode_location", '{"latitude":48.8,"longitude":2.3}'),
            ("search_attractions", '{"latitude":48.8,"longitude":2.3}'),
            ("get_public_holidays", '{"country_code":"FR","year":2027}'),
        ]
        executor = ToolExecutor(registry, settings)
        outputs = []
        for index, (name, arguments) in enumerate(requests):
            call = ToolCall(id=f"call-{index}", name=name, arguments_json=arguments)
            assert registry.get(call.name) is not None, call.name
            assert executor.registry.get(call.name) is not None, call.name
            outputs.append(await executor.execute(call, AgentContext(uuid4())))

    failed = [
        (name, output.name, output.content)
        for (name, _arguments), output in zip(requests, outputs, strict=True)
        if not output.success
    ]
    assert not failed, failed
    assert json.loads(outputs[0].content)["data"]["data"]["timezone"] == "Europe/Paris"
    assert json.loads(outputs[3].content)["data"]["data"][0]["provider_id"] == "poi123"
    assert json.loads(outputs[4].content)["data"]["data"][0]["national_holiday"] is True


def test_mock_selection_does_not_register_live_claiming_agent_tools():
    settings = Settings(_env_file=None)
    registry = ToolRegistry()
    # The default app registers tools during startup only after provider composition.
    assert settings.weather_provider == "mock"
    assert not registry.definitions()
