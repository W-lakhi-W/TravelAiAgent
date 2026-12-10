"""LiteAPI rates adapter, normalization, and validation tests use mocked HTTP only."""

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
from app.providers.errors import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderRateLimited,
    ProviderResponseError,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.providers.liteapi import LiteAPIProvider
from app.providers.registry import build_provider_registry
from app.providers.schemas import HotelOffer, HotelRoomRate, HotelSearchResult
from app.services.provider_search import (
    HotelOccupancy,
    HotelSearchInput,
    HotelSearchService,
)


def future_day(days: int = 30) -> str:
    return (datetime.now(UTC).date() + timedelta(days=days)).isoformat()


def search_request(**overrides):
    return {
        "city_name": "New York",
        "country_code": "us",
        "check_in_date": future_day(),
        "check_out_date": future_day(33),
        "occupancies": [{"adults": 2, "children": [8]}],
        "guest_nationality": "us",
        "currency": "usd",
        **overrides,
    }


def lite_response(*, sandbox=True):
    return {
        "data": [
            {
                "hotelId": "lp_test_1",
                "roomTypes": [
                    {
                        "roomTypeId": "roomtype_1",
                        "offerId": "offer_preserve_this_id",
                        "offerRetailRate": {
                            "amount": "246.75",
                            "currency": "USD",
                            "taxesAndFees": [
                                {
                                    "included": True,
                                    "description": "City tax",
                                    "amount": "16.25",
                                    "currency": "USD",
                                }
                            ],
                        },
                        "paymentTypes": ["NUITEE_PAY"],
                        "rates": [
                            {
                                "rateId": "rate_1",
                                "occupancyNumber": 1,
                                "name": "Deluxe King Room",
                                "mappedRoomId": "mapped_77",
                                "boardName": "Breakfast Included",
                                "retailRate": {
                                    "total": [{"amount": "246.75", "currency": "USD"}],
                                    "taxesAndFees": [
                                        {
                                            "included": True,
                                            "description": "City tax",
                                            "amount": "16.25",
                                            "currency": "USD",
                                        }
                                    ],
                                },
                                "cancellationPolicies": {
                                    "refundableTag": "RFN",
                                    "cancelPolicyInfos": [
                                        {
                                            "cancelTime": "2030-01-01 12:00:00",
                                            "timezone": "UTC",
                                            "amount": "20.00",
                                            "currency": "USD",
                                            "type": "amount",
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
            }
        ],
        "hotels": [
            {
                "id": "lp_test_1",
                "name": "A Test Hotel",
                "address": "1 Example Street",
                "city": "New York",
                "country": "United States",
                "latitude": 40.71,
                "longitude": -74.0,
                "starRating": 4,
                "rating": 8.8,
                "reviewCount": 120,
                "main_photo": "https://images.example.test/hotel.jpg",
                "amenities": ["Wi-Fi", "Pool"],
            }
        ],
        "sandbox": sandbox,
    }


def provider(client: httpx.AsyncClient, **kwargs) -> LiteAPIProvider:
    return LiteAPIProvider(
        client,
        base_url="https://api.liteapi.travel/v3.0",
        api_key="sandbox-secret",
        **kwargs,
    )


@pytest.mark.asyncio
async def test_prebook_rate_sends_one_request_without_payment_sdk():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"data": {"prebookId": "pre_123", "price": "101.25", "currency": "USD"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await provider(client, retries=3).prebook_rate("offer_123")

    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].url == "https://book.liteapi.travel/v3.0/rates/prebook"
    assert seen[0].headers["X-API-Key"] == "sandbox-secret"
    assert json.loads(seen[0].content) == {"offerId": "offer_123", "usePaymentSdk": False}
    assert result["prebook_id"] == "pre_123"
    assert result["price"] == Decimal("101.25")
    assert result["currency"] == "USD"


@pytest.mark.asyncio
async def test_sandbox_book_rate_uses_account_card_and_never_retries():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {"bookingId": "hotel_123", "status": "CONFIRMED"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = provider(client, retries=4, source_mode="sandbox")
        result = await adapter.book_rate(
            prebook_id="pre_123",
            client_reference="local_123",
            holder={"firstName": "A", "lastName": "B", "email": "a@example.com"},
            guests=[
                {
                    "occupancy_number": 1,
                    "first_name": "A",
                    "last_name": "B",
                    "email": "a@example.com",
                }
            ],
        )

    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/v3.0/rates/book"
    body = json.loads(seen[0].content)
    assert body["prebookId"] == "pre_123"
    assert body["clientReference"] == "local_123"
    assert body["payment"] == {"method": "ACC_CREDIT_CARD"}
    assert result["bookingId"] == "hotel_123"


def test_hotel_search_validation_and_all_supported_location_modes():
    HotelSearchInput(**search_request())
    HotelSearchInput(**search_request(city_name=None, country_code=None, hotel_ids=["lp1"]))
    HotelSearchInput(**search_request(city_name=None, country_code=None, place_id="place123"))
    HotelSearchInput(
        **search_request(
            city_name=None,
            country_code=None,
            latitude=40.7,
            longitude=-74.0,
            radius=5000,
        )
    )
    HotelSearchInput(**search_request(city_name=None, country_code=None, iata_code="JFK"))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(city_name=None, country_code=None))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(city_name=None, country_code="US"))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(country_code="ZZ"))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(currency="ZZZ"))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(check_out_date=future_day()))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(check_in_date="2000-01-01"))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(occupancies=[{"adults": 1, "children": [18]}]))
    with pytest.raises(ValidationError):
        HotelSearchInput(**search_request(occupancies=[{"adults": 1, "children": [-1]}]))
    with pytest.raises(ValidationError):
        HotelOccupancy(adults=0)


@pytest.mark.asyncio
async def test_liteapi_selection_requires_key_but_blank_optional_key_is_none():
    settings = Settings(_env_file=None, liteapi_api_key="  ")
    assert settings.liteapi_api_key is None
    selected = Settings(_env_file=None, hotel_provider="liteapi")

    async def no_request(_: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(no_request)) as client:
        with pytest.raises(ProviderConfigurationError):
            build_provider_registry(
                selected, client, cache=MemoryCache(), limiter=LocalRequestLimiter()
            )


@pytest.mark.asyncio
async def test_liteapi_request_and_response_normalization():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=lite_response())

    settings = Settings(_env_file=None, hotel_provider="liteapi", liteapi_api_key="fake-test-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers = build_provider_registry(
            settings, client, cache=MemoryCache(), limiter=LocalRequestLimiter()
        )
        result = await HotelSearchService(providers.hotels, provider_name="liteapi").search(
            HotelSearchInput(
                **search_request(
                    star_ratings=[4, 4.5], facilities=[1, 5], refundable_rates_only=True
                )
            )
        )

    assert seen[0].url.path == "/v3.0/hotels/rates"
    assert seen[0].headers["X-API-Key"] == "fake-test-key"
    body = json.loads(seen[0].content)
    assert body["occupancies"] == [{"adults": 2, "children": [8]}]
    assert body["cityName"] == "New York"
    assert body["countryCode"] == "US"
    assert body["starRating"] == [4, 4.5]
    assert body["facilities"] == [1, 5]
    assert body["refundableRatesOnly"] is True
    assert body["roomMapping"] is True
    assert body["includeHotelData"] is True
    assert body["timeout"] == 30
    assert body["limit"] == 20
    assert result.source_mode == "sandbox"
    assert len(result.hotels) == 1
    hotel = result.hotels[0]
    assert hotel.hotel_id == "lp_test_1"
    assert hotel.hotel_name == "A Test Hotel"
    rate = hotel.rates[0]
    assert rate.offer_id == "offer_preserve_this_id"
    assert rate.room_id == "roomtype_1"
    assert rate.mapped_room_id == "mapped_77"
    assert rate.total_price == Decimal("246.75")
    assert rate.currency == "USD"
    assert rate.refundable is True
    assert rate.payment_types == ["NUITEE_PAY"]
    assert rate.taxes_and_fees[0].amount == Decimal("16.25")
    policy = rate.occupancy_rates[0].cancellation_policies[0]
    assert policy.cancel_at.tzinfo is not None
    assert policy.amount == Decimal("20.00")


@pytest.mark.asyncio
async def test_hotel_service_sorts_and_limits_normalized_results():
    class FakeProvider:
        async def search_hotels(self, request):
            return HotelSearchResult(
                provider="liteapi",
                source_mode="sandbox",
                retrieved_at=datetime.now(UTC),
                hotels=[
                    HotelOffer(
                        hotel_id="low-star",
                        provider="liteapi",
                        star_rating=3,
                        rates=[HotelRoomRate(total_price=Decimal("1"))],
                    ),
                    HotelOffer(
                        hotel_id="high-star",
                        provider="liteapi",
                        star_rating=5,
                        rates=[HotelRoomRate(total_price=Decimal("50"))],
                    ),
                ],
            )

    request = HotelSearchInput(**search_request(maximum_results=1, sort_by="star_rating"))
    result = await HotelSearchService(FakeProvider(), provider_name="liteapi").search(request)
    assert [hotel.hotel_id for hotel in result.hotels] == ["high-star"]


@pytest.mark.asyncio
async def test_hotel_ids_and_multi_room_occupancy_are_serialized_without_changes():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [], "hotels": [], "sandbox": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        search = HotelSearchInput(
            **search_request(
                city_name=None,
                country_code=None,
                hotel_ids=["lp1", "lp2"],
                occupancies=[{"adults": 2}, {"adults": 1, "children": [5, 12]}],
            )
        )
        result = await provider(client).search_hotels(search)
    body = json.loads(seen[0].content)
    assert body["hotelIds"] == ["lp1", "lp2"]
    assert body["occupancies"] == [
        {"adults": 2, "children": []},
        {"adults": 1, "children": [5, 12]},
    ]
    assert result.hotels == []
    assert result.source_mode == "sandbox"


@pytest.mark.asyncio
async def test_liteapi_empty_optional_fields_and_live_sandbox_flag():
    async def empty(_: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(empty)) as client:
        result = await provider(client).search_hotels(HotelSearchInput(**search_request()))
    assert result.hotels == []

    async def live(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=lite_response(sandbox=False))

    async with httpx.AsyncClient(transport=httpx.MockTransport(live)) as client:
        with pytest.raises(ProviderResponseError):
            await provider(client).search_hotels(HotelSearchInput(**search_request()))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "exception"),
    [
        (401, ProviderAuthenticationError),
        (403, ProviderAuthenticationError),
        (429, ProviderRateLimited),
        (503, ProviderUnavailable),
    ],
)
async def test_liteapi_http_failures_are_sanitized_without_post_retries(status, exception):
    calls = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(exception):
            await provider(client, retries=3).search_hotels(HotelSearchInput(**search_request()))
    assert calls == 1


@pytest.mark.asyncio
async def test_liteapi_timeout_and_provider_level_error_payload():
    async def timeout(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(ProviderTimeout):
            await provider(client).search_hotels(HotelSearchInput(**search_request()))

    async def error(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"code": 2001}, "message": "not available"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(error)) as client:
        with pytest.raises(ProviderResponseError):
            await provider(client).search_hotels(HotelSearchInput(**search_request()))


@pytest.mark.asyncio
async def test_search_hotels_tool_executes_with_mocked_liteapi():
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=lite_response())

    settings = Settings(_env_file=None, hotel_provider="liteapi", liteapi_api_key="fake-key")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        providers = build_provider_registry(
            settings, client, cache=MemoryCache(), limiter=LocalRequestLimiter()
        )
        registry = ToolRegistry()
        register_travel_tools(registry, providers, settings)
        tool = registry.get("search_hotels")
        assert tool is not None
        args = tool.arguments_model(
            **{
                "city_name": "New York",
                "country_code": "US",
                "check_in_date": future_day(),
                "check_out_date": future_day(33),
                "occupancies": [{"adults": 2, "children": [8]}],
                "guest_nationality": "US",
            }
        )
        result = await tool.handler(AgentContext(user_id=uuid4()), args)
    assert result["provider"] == "liteapi"
    assert result["source_mode"] == "sandbox"
    assert result["hotels"][0]["rates"][0]["offer_id"] == "offer_preserve_this_id"
