"""FastAPI dependency for the active app's provider registry."""

from fastapi import Request

from app.providers.contracts import (
    AttractionsProvider,
    FlightProvider,
    GeocodingProvider,
    HolidaysProvider,
    HotelProvider,
    WeatherProvider,
)
from app.providers.registry import ProviderRegistry


def get_provider_registry(request: Request) -> ProviderRegistry:
    """Resolve provider dependencies from app-scoped lifecycle state."""
    return request.app.state.providers


def get_flight_provider(request: Request) -> FlightProvider:
    return request.app.state.providers.flights


def get_hotel_provider(request: Request) -> HotelProvider:
    return request.app.state.providers.hotels


def get_weather_provider(request: Request) -> WeatherProvider:
    return request.app.state.providers.weather


def get_geocoding_provider(request: Request) -> GeocodingProvider:
    return request.app.state.providers.geocoding


def get_attractions_provider(request: Request) -> AttractionsProvider:
    return request.app.state.providers.attractions


def get_holidays_provider(request: Request) -> HolidaysProvider:
    return request.app.state.providers.holidays
