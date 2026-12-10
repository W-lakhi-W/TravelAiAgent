"""Authenticated hotel availability and rate search endpoint."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.services.offer_storage import store_hotel_search
from app.services.provider_search import HotelSearchInput, HotelSearchService

router = APIRouter(prefix="/hotels", tags=["hotels"])


@router.post("/search")
async def search_hotels(
    request: HotelSearchInput,
    _user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Any:
    """Search rates without prebooking or reserving a hotel room."""
    result = await HotelSearchService(
        providers.hotels, provider_name=settings.hotel_provider
    ).search(request)
    return await store_hotel_search(session, _user.id, request, result)
