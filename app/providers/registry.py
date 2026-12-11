"""Provider dependency registry and live/mock composition root."""

from dataclasses import dataclass
from typing import Any

import httpx
from groq import AsyncGroq

from app.core.config import Settings
from app.providers.cache import AsyncCache, RequestLimiter
from app.providers.contracts import (
    AttractionsProvider,
    CountryPort,
    FlightPricePort,
    FlightProvider,
    FlightTrackingPort,
    GeocodingProvider,
    HolidayPort,
    HolidaysProvider,
    HotelProvider,
    HotelRatePort,
    LlmPort,
    MapFeaturesPort,
    OpenMeteoPort,
    PaymentProvider,
    PoiPort,
    ReverseGeocodingPort,
    RoutingPort,
    WeatherProvider,
)
from app.providers.duffel import DuffelProvider
from app.providers.errors import ProviderConfigurationError
from app.providers.groq import GroqProvider
from app.providers.liteapi import LiteApiSandboxProvider
from app.providers.mocks import MockFlightPriceProvider, MockPaymentProvider, MockProviders
from app.providers.nager_date import NagerDateProvider
from app.providers.nominatim import NominatimProvider
from app.providers.open_meteo import OpenMeteoProvider
from app.providers.open_trip_map import OpenTripMapProvider
from app.providers.opensky import OpenSkyProvider
from app.providers.openstreetmap import OpenStreetMapProvider
from app.providers.osrm import OSRMProvider
from app.providers.razorpay import RazorpayProvider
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
    flights: FlightProvider
    hotels: HotelProvider
    weather: WeatherProvider
    geocoding: GeocodingProvider
    attractions: AttractionsProvider
    holidays: HolidaysProvider
    payments: PaymentProvider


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
    """Build app-scoped providers, with explicit independent domain selections."""
    mocks = MockProviders()
    common = {
        "retries": settings.provider_max_retries,
        "cache": cache,
        "limiter": limiter,
        "max_response_bytes": settings.max_provider_response_bytes,
    }
    global_live = not settings.use_mock_providers

    def require_secret(value: Any, variable_name: str, provider: str) -> str:
        secret = _secret(value)
        if not secret:
            raise ProviderConfigurationError(
                provider, f"{variable_name} is required for the selected provider"
            )
        return secret

    if settings.flight_provider == "serpapi":
        require_secret(settings.serpapi_api_key, "SERPAPI_API_KEY", "serpapi")
    if settings.flight_provider == "duffel":
        token = require_secret(settings.duffel_api_token, "DUFFEL_API_TOKEN", "duffel")
        if not token.startswith("duffel_test_"):
            raise ProviderConfigurationError("duffel", "DUFFEL_API_TOKEN must be a test-mode token")
    if settings.hotel_provider == "liteapi":
        require_secret(settings.liteapi_api_key, "LITEAPI_API_KEY", "liteapi")
    if settings.payment_provider == "razorpay":
        payment_key_id = require_secret(settings.razorpay_key_id, "RAZORPAY_KEY_ID", "razorpay")
        payment_key_secret = require_secret(
            settings.razorpay_key_secret, "RAZORPAY_KEY_SECRET", "razorpay"
        )
        payment_webhook_secret = require_secret(
            settings.razorpay_webhook_secret, "RAZORPAY_WEBHOOK_SECRET", "razorpay"
        )
        expected_prefix = "rzp_test_" if settings.razorpay_test_mode else "rzp_live_"
        if not payment_key_id.startswith(expected_prefix):
            raise ProviderConfigurationError(
                "razorpay", "Razorpay key ID does not match the configured payment mode"
            )
    if settings.weather_provider == "open_meteo":
        has_licensed_endpoint = bool(settings.open_meteo_api_key) and (
            "customer-api.open-meteo.com" in settings.open_meteo_base_url
        )
        if settings.provider_use_case != "non_commercial" and not has_licensed_endpoint:
            raise ProviderConfigurationError(
                "open_meteo",
                "A non-commercial use declaration or licensed API endpoint is required",
            )
    if settings.attractions_provider == "opentripmap":
        require_secret(settings.opentripmap_api_key, "OPENTRIPMAP_API_KEY", "opentripmap")
        if settings.provider_use_case != "non_commercial":
            raise ProviderConfigurationError(
                "opentripmap", "The configured OpenTripMap plan must permit non-commercial use"
            )
    if settings.holidays_provider not in {"mock", "nager_date"}:
        raise ProviderConfigurationError("nager_date", "Unsupported holiday provider selection")

    need_open_meteo = global_live or settings.weather_provider == "open_meteo"
    need_nominatim = global_live or settings.geocoding_provider == "nominatim"
    need_opentripmap = global_live or settings.attractions_provider == "opentripmap"
    need_serpapi = global_live or settings.flight_provider == "serpapi"
    need_liteapi = global_live or settings.hotel_provider == "liteapi"

    open_meteo = (
        OpenMeteoProvider(
            client,
            base_url=settings.open_meteo_base_url,
            geocoding_base_url=settings.open_meteo_geocoding_base_url,
            api_key=_secret(settings.open_meteo_api_key),
            non_commercial_use=settings.provider_use_case == "non_commercial",
            cache_ttl=settings.weather_cache_ttl_seconds,
            **common,
        )
        if need_open_meteo
        else mocks
    )
    nominatim = (
        NominatimProvider(
            client,
            base_url=settings.nominatim_base_url,
            contact=settings.nominatim_contact,
            user_agent=settings.nominatim_user_agent,
            cache_ttl=settings.geocoding_cache_ttl_seconds,
            **common,
        )
        if need_nominatim
        else mocks
    )
    opentripmap = (
        OpenTripMapProvider(
            client,
            base_url=settings.opentripmap_base_url,
            api_key=_secret(settings.opentripmap_api_key),
            non_commercial_use=settings.provider_use_case == "non_commercial",
            cache_ttl=settings.attractions_cache_ttl_seconds,
            **common,
        )
        if need_opentripmap
        else mocks
    )
    serpapi = (
        SerpApiFlightsProvider(
            client,
            endpoint=settings.serpapi_base_url,
            api_key=_secret(settings.serpapi_api_key),
            **common,
        )
        if need_serpapi
        else MockFlightPriceProvider()
    )
    duffel = (
        DuffelProvider(
            client,
            base_url=settings.duffel_base_url,
            token=require_secret(settings.duffel_api_token, "DUFFEL_API_TOKEN", "duffel"),
            api_version=settings.duffel_api_version,
            timeout_seconds=settings.duffel_timeout_seconds,
            retries=0,
            cache=None,
            limiter=limiter,
            max_response_bytes=settings.max_provider_response_bytes,
        )
        if settings.flight_provider == "duffel"
        else None
    )
    liteapi = (
        LiteApiSandboxProvider(
            client,
            base_url=settings.liteapi_base_url,
            api_key=_secret(settings.liteapi_api_key),
            timeout_seconds=settings.liteapi_timeout_seconds,
            max_results=settings.liteapi_max_results,
            source_mode=settings.liteapi_source_mode,
            **common,
        )
        if need_liteapi
        else mocks
    )
    domain_flights = (
        duffel
        if settings.flight_provider == "duffel"
        else serpapi
        if settings.flight_provider == "serpapi"
        else MockFlightPriceProvider()
    )
    domain_hotels = liteapi if settings.hotel_provider == "liteapi" else mocks
    domain_weather = open_meteo if settings.weather_provider == "open_meteo" else mocks
    domain_geocoding = nominatim if settings.geocoding_provider == "nominatim" else mocks
    domain_attractions = opentripmap if settings.attractions_provider == "opentripmap" else mocks
    holiday_provider = (
        NagerDateProvider(
            client,
            base_url=settings.nager_date_base_url,
            cache_ttl=settings.holidays_cache_ttl_seconds,
            **common,
        )
        if settings.holidays_provider == "nager_date"
        else mocks
    )
    payment_provider = (
        RazorpayProvider(
            client,
            base_url=settings.razorpay_base_url,
            key_id=payment_key_id,
            key_secret=payment_key_secret,
            webhook_secret=payment_webhook_secret,
            test_mode=settings.razorpay_test_mode,
            timeout_seconds=settings.provider_timeout_seconds,
            retries=0,
            cache=None,
            limiter=limiter,
            max_response_bytes=settings.max_provider_response_bytes,
        )
        if settings.payment_provider == "razorpay"
        else MockPaymentProvider()
    )

    if not global_live:
        return ProviderRegistry(
            groq=mocks,
            open_meteo=open_meteo,
            opentripmap=opentripmap,
            nominatim=nominatim,
            openstreetmap=mocks,
            osrm=mocks,
            opensky=mocks,
            rest_countries=mocks,
            nager_date=holiday_provider,
            serpapi=serpapi,
            liteapi=liteapi,
            flights=domain_flights,
            hotels=domain_hotels,
            weather=domain_weather,
            geocoding=domain_geocoding,
            attractions=domain_attractions,
            holidays=holiday_provider,
            payments=payment_provider,
        )

    return ProviderRegistry(
        groq=GroqProvider(groq_client),
        open_meteo=open_meteo,
        opentripmap=opentripmap,
        nominatim=nominatim,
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
        nager_date=(
            holiday_provider
            if settings.holidays_provider == "nager_date"
            else NagerDateProvider(
                client,
                base_url=settings.nager_date_base_url,
                cache_ttl=settings.holidays_cache_ttl_seconds,
                **common,
            )
        ),
        serpapi=serpapi,
        liteapi=liteapi,
        flights=domain_flights,
        hotels=domain_hotels,
        weather=domain_weather,
        geocoding=domain_geocoding,
        attractions=domain_attractions,
        holidays=holiday_provider,
        payments=payment_provider,
    )
