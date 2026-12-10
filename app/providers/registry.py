"""Provider dependency registry and live/mock composition root."""

from dataclasses import dataclass
from typing import Any

import httpx
from groq import AsyncGroq

from app.core.config import Settings
from app.providers.cache import AsyncCache, RequestLimiter
from app.providers.contracts import (
    CountryPort,
    FlightPricePort,
    FlightTrackingPort,
    HolidayPort,
    HotelRatePort,
    LlmPort,
    MapFeaturesPort,
    OpenMeteoPort,
    PoiPort,
    ReverseGeocodingPort,
    RoutingPort,
)
from app.providers.groq import GroqProvider
from app.providers.liteapi import LiteApiSandboxProvider
from app.providers.mocks import MockFlightPriceProvider, MockProviders
from app.providers.nager_date import NagerDateProvider
from app.providers.nominatim import NominatimProvider
from app.providers.open_meteo import OpenMeteoProvider
from app.providers.open_trip_map import OpenTripMapProvider
from app.providers.opensky import OpenSkyProvider
from app.providers.openstreetmap import OpenStreetMapProvider
from app.providers.osrm import OSRMProvider
from app.providers.rest_countries import RestCountriesProvider
from app.providers.serpapi import SerpApiFlightsProvider


@dataclass(slots=True)
class ProviderRegistry:
    """App-scoped, replaceable provider dependencies."""

    groq: LlmPort
    open_meteo: OpenMeteoPort
    opentripmap: PoiPort
    nominatim: ReverseGeocodingPort
    openstreetmap: MapFeaturesPort
    osrm: RoutingPort
    opensky: FlightTrackingPort
    rest_countries: CountryPort
    nager_date: HolidayPort
    serpapi: FlightPricePort
    liteapi: HotelRatePort


def _secret(value: Any) -> str | None:
    return value.get_secret_value() if value is not None else None


def build_provider_registry(
    settings: Settings,
    client: httpx.AsyncClient,
    *,
    cache: AsyncCache,
    limiter: RequestLimiter,
    groq_client: AsyncGroq | None = None,
) -> ProviderRegistry:
    """Build app-scoped adapters; mock mode is the credential-free default."""
    if settings.use_mock_providers:
        mocks = MockProviders()
        return ProviderRegistry(
            groq=mocks,
            open_meteo=mocks,
            opentripmap=mocks,
            nominatim=mocks,
            openstreetmap=mocks,
            osrm=mocks,
            opensky=mocks,
            rest_countries=mocks,
            nager_date=mocks,
            serpapi=MockFlightPriceProvider(),
            liteapi=mocks,
        )

    common = {
        "retries": settings.provider_max_retries,
        "cache": cache,
        "limiter": limiter,
    }
    return ProviderRegistry(
        groq=GroqProvider(groq_client),
        open_meteo=OpenMeteoProvider(
            client,
            base_url=settings.open_meteo_base_url,
            geocoding_base_url=settings.open_meteo_geocoding_base_url,
            api_key=_secret(settings.open_meteo_api_key),
            non_commercial_use=settings.provider_use_case == "non_commercial",
            cache_ttl=settings.provider_cache_ttl_seconds,
            **common,
        ),
        opentripmap=OpenTripMapProvider(
            client,
            base_url=settings.opentripmap_base_url,
            api_key=_secret(settings.opentripmap_api_key),
            non_commercial_use=settings.provider_use_case == "non_commercial",
            cache_ttl=settings.provider_cache_ttl_seconds,
            **common,
        ),
        nominatim=NominatimProvider(
            client,
            base_url=settings.nominatim_base_url,
            contact=settings.nominatim_contact,
            cache_ttl=max(settings.provider_cache_ttl_seconds, 86400),
            **common,
        ),
        openstreetmap=OpenStreetMapProvider(
            client,
            endpoint=settings.overpass_base_url,
            cache_ttl=max(settings.provider_cache_ttl_seconds, 3600),
            **common,
        ),
        osrm=OSRMProvider(
            client,
            base_url=settings.osrm_base_url,
            non_commercial_use=settings.provider_use_case == "non_commercial",
            cache_ttl=max(settings.provider_cache_ttl_seconds, 3600),
            **common,
        ),
        opensky=OpenSkyProvider(
            client,
            base_url=settings.opensky_base_url,
            client_id=_secret(settings.opensky_client_id),
            client_secret=_secret(settings.opensky_client_secret),
            **common,
        ),
        rest_countries=RestCountriesProvider(
            client,
            base_url=settings.restcountries_base_url,
            api_key=_secret(settings.restcountries_api_key),
            **common,
        ),
        nager_date=NagerDateProvider(client, base_url=settings.nager_date_base_url, **common),
        serpapi=SerpApiFlightsProvider(
            client,
            endpoint=settings.serpapi_base_url,
            api_key=_secret(settings.serpapi_api_key),
            **common,
        ),
        liteapi=LiteApiSandboxProvider(
            client,
            base_url=settings.liteapi_base_url,
            api_key=_secret(settings.liteapi_api_key),
            **common,
        ),
    )
