"""FastAPI dependency for the active app's provider registry."""

from fastapi import Request

from app.providers.registry import ProviderRegistry


def get_provider_registry(request: Request) -> ProviderRegistry:
    """Resolve provider dependencies from app-scoped lifecycle state."""
    return request.app.state.providers
