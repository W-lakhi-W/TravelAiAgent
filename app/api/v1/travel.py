"""Authenticated endpoints for read-only travel information providers."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.db.models import User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.providers.schemas import (
    Forecast,
    Location,
    PointOfInterest,
    ProviderResult,
    PublicHoliday,
)
from app.services.provider_search import (
    AttractionsInput,
    AttractionsService,
    CoordinateInput,
    ForecastInput,
    GeocodingInput,
    GeocodingService,
    HolidayInput,
    HolidayService,
    WeatherService,
)

router = APIRouter(prefix="/travel", tags=["travel information"])


@router.get("/weather", response_model=ProviderResult[Forecast | None])
async def weather(
    latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
    _user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    forecast_days: Annotated[int, Query(ge=1, le=16)] = 7,
) -> ProviderResult[Forecast | None]:
    """Return a timezone-aware forecast for a coordinate."""
    return await WeatherService(
        providers.weather, provider_name=settings.weather_provider
    ).forecast(ForecastInput(latitude=latitude, longitude=longitude, days=forecast_days))


@router.get("/geocode", response_model=ProviderResult[list[Location]])
async def geocode(
    query: Annotated[str, Query(min_length=2, max_length=200)],
    _user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    limit: Annotated[int, Query(ge=1, le=40)] = 5,
) -> ProviderResult[list[Location]]:
    """Resolve a complete location query; this endpoint is not autocomplete."""
    return await GeocodingService(
        providers.geocoding, provider_name=settings.geocoding_provider
    ).search(GeocodingInput(query=query, limit=limit))


@router.get("/reverse-geocode", response_model=ProviderResult[Location | None])
async def reverse_geocode(
    latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
    _user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> ProviderResult[Location | None]:
    """Resolve coordinates to a human-readable location."""
    return await GeocodingService(
        providers.geocoding, provider_name=settings.geocoding_provider
    ).reverse(CoordinateInput(latitude=latitude, longitude=longitude))


@router.get("/attractions", response_model=ProviderResult[list[PointOfInterest]])
async def attractions(
    latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
    _user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    radius: Annotated[int, Query(ge=1, le=100_000)] = 1000,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    category: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
) -> ProviderResult[list[PointOfInterest]]:
    """List nearby places, with optional local filtering by returned categories."""
    return await AttractionsService(
        providers.attractions, provider_name=settings.attractions_provider
    ).nearby(
        AttractionsInput(
            latitude=latitude,
            longitude=longitude,
            radius_meters=radius,
            limit=limit,
            category=category,
        )
    )


@router.get("/holidays/{country_code}/{year}", response_model=ProviderResult[list[PublicHoliday]])
async def holidays(
    country_code: Annotated[str, Path(min_length=2, max_length=2, pattern=r"^[A-Za-z]{2}$")],
    year: Annotated[int, Path(ge=1, le=9999)],
    _user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> ProviderResult[list[PublicHoliday]]:
    """List public holidays from the selected provider."""
    return await HolidayService(
        providers.holidays, provider_name=settings.holidays_provider
    ).search(HolidayInput(country_code=country_code, year=year))
