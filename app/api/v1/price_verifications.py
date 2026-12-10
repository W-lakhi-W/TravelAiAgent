"""Authenticated verification history and explicit changed-price approval."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_authenticated_user
from app.db.database import get_db_session
from app.db.models import User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.schemas.price_verification import PriceApprovalRequest
from app.services.price_verification import (
    FlightPriceVerificationService,
    HotelPriceVerificationService,
    OfferApprovalService,
    VerificationConflict,
    get_verification,
)

router = APIRouter(tags=["price verification"])


@router.post("/flights/offers/{offer_id}/verify")
async def verify_flight(
    offer_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    try:
        return await FlightPriceVerificationService(session, providers).verify(user.id, offer_id)
    except LookupError:
        raise HTTPException(404, "Offer not found") from None


@router.post("/hotels/offers/{offer_id}/verify")
async def verify_hotel(
    offer_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    try:
        return await HotelPriceVerificationService(session, providers).verify(user.id, offer_id)
    except LookupError:
        raise HTTPException(404, "Offer not found") from None


@router.get("/price-verifications/{verification_id}")
async def read_verification(
    verification_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    try:
        return await get_verification(session, user.id, verification_id)
    except LookupError:
        raise HTTPException(404, "Verification not found") from None


@router.post("/price-verifications/{verification_id}/approve")
async def approve_verification(
    verification_id: UUID,
    body: PriceApprovalRequest,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    try:
        return await OfferApprovalService(session).approve(
            user.id, verification_id, body.verified_price, body.currency
        )
    except LookupError:
        raise HTTPException(404, "Verification not found") from None
    except VerificationConflict as exc:
        raise HTTPException(409, str(exc)) from None
