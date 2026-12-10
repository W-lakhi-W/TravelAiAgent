"""Offline tests for provider registration and shared HTTP behavior."""

import httpx
import pytest
from pydantic import BaseModel

from app.providers.cache import LocalRequestLimiter, MemoryCache
from app.providers.errors import ProviderRateLimited, ProviderResponseError
from app.providers.http import JsonProvider


class _Value(BaseModel):
    value: int


@pytest.mark.asyncio
async def test_app_uses_offline_mock_provider_set(client) -> None:
    providers = client.app.state.providers

    assert await providers.open_meteo.forecast(0, 0) is None
    assert await providers.nominatim.search("somewhere") == []
    assert await providers.opensky.states() == []


@pytest.mark.asyncio
async def test_provider_http_cache_reuses_get_response() -> None:
    request_count = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(200, json={"value": 7})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = JsonProvider("test", client, cache=MemoryCache())
        first = await provider.request_json("GET", "https://provider.example/data", cache_ttl=60)
        second = await provider.request_json("GET", "https://provider.example/data", cache_ttl=60)

    assert provider.validate(first, _Value).value == 7
    assert second == first
    assert request_count == 1


@pytest.mark.asyncio
async def test_provider_retries_after_429() -> None:
    request_count = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"value": 9})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = JsonProvider("test", client, retries=1)
        result = await provider.request_json("GET", "https://provider.example/data")

    assert result == {"value": 9}
    assert request_count == 2


@pytest.mark.asyncio
async def test_local_provider_quota_fails_closed() -> None:
    limiter = LocalRequestLimiter()
    await limiter.wait("test-provider", 0, ((1, 3600),))
    with pytest.raises(ProviderRateLimited):
        await limiter.wait("test-provider", 0, ((1, 3600),))


def test_provider_schema_errors_do_not_include_upstream_payload() -> None:
    async def unused(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    provider = JsonProvider("test", httpx.AsyncClient(transport=httpx.MockTransport(unused)))
    with pytest.raises(ProviderResponseError, match="unexpected response"):
        provider.validate({"value": "bad"}, _Value)
