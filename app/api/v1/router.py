"""Versioned API router."""

from fastapi import APIRouter

from app.api.v1.flights import router as flights_router
from app.api.v1.hotels import router as hotels_router
from app.api.v1.travel import router as travel_router

router = APIRouter()
router.include_router(travel_router)
router.include_router(flights_router)
router.include_router(hotels_router)


@router.get("/", tags=["system"])
async def versioned_root() -> dict[str, str]:
    """Return basic API version information."""
    return {"api": "v1", "status": "ok"}
