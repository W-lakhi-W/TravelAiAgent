"""Versioned API router."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/", tags=["system"])
async def versioned_root() -> dict[str, str]:
    """Return basic API version information."""
    return {"api": "v1", "status": "ok"}
