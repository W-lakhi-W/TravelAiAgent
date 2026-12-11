"""Versioned API router."""

from fastapi import APIRouter

from app.api.v1.bookings import router as bookings_router
from app.api.v1.flights import router as flights_router
from app.api.v1.hotels import router as hotels_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.memory import router as memory_router
from app.api.v1.payments import router as payments_router
from app.api.v1.price_verifications import router as price_verifications_router
from app.api.v1.travel import router as travel_router
from app.api.v1.trips import router as trips_router

router = APIRouter()
router.include_router(travel_router)
router.include_router(flights_router)
router.include_router(bookings_router)
router.include_router(hotels_router)
router.include_router(jobs_router)
router.include_router(price_verifications_router)
router.include_router(payments_router)
router.include_router(trips_router)
router.include_router(memory_router)


@router.get("/", tags=["system"])
async def versioned_root() -> dict[str, str]:
    """Return basic API version information."""
    return {"api": "v1", "status": "ok"}
