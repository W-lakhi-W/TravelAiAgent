"""Authenticated flight offer search endpoint."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.services.offer_storage import store_flight_search
from app.services.provider_search import FlightSearchInput, FlightSearchService

router = APIRouter(prefix="/flights", tags=["flights"])


@router.post("/search")
async def search_flights(
    request: FlightSearchInput,
    _user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Any:
    """Search current offers; results are informational and never create a booking."""
    result = await FlightSearchService(
        providers.flights, provider_name=settings.flight_provider
    ).search(request)
    return await store_flight_search(session, _user.id, request, result)
