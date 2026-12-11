"""FastAPI bearer-token and request-rate-limit dependencies."""

import hashlib
import logging
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.tokens import InvalidToken, decode_token
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import User
from app.db.repositories import UserRepository
from app.providers.cache import RequestLimiter
from app.providers.errors import ProviderRateLimited

logger = logging.getLogger(__name__)

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/login", auto_error=False, scheme_name="BearerAuth"
)


def get_auth_settings(request: Request) -> Settings:
    return request.app.state.settings


async def enforce_auth_rate_limit(request: Request) -> None:
    """Use the app's local or Redis limiter to bound auth attempts by client IP."""
    limiter: RequestLimiter = request.app.state.auth_limiter
    ip_address = request.client.host if request.client else "unknown"
    ip_key = hashlib.sha256(ip_address.encode()).hexdigest()[:24]
    endpoint = request.url.path.rsplit("/", 1)[-1]
    try:
        await limiter.wait(
            f"auth:{endpoint}:ip:{ip_key}",
            minimum_interval=0,
            quota_windows=((request.app.state.settings.auth_rate_limit_per_minute, 60),),
        )
    except ProviderRateLimited as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts",
            headers={"Retry-After": "60"},
        ) from exc
    except Exception as exc:
        logger.warning(
            "Authentication rate limiter unavailable; applying process-local limit",
            extra={"failure": type(exc).__name__, "endpoint": endpoint},
        )
        local_limiter = request.app.state.local_rate_limiter
        try:
            await local_limiter.wait(
                f"auth:{endpoint}:ip:{ip_key}",
                minimum_interval=0,
                quota_windows=((request.app.state.settings.auth_rate_limit_per_minute, 60),),
            )
        except ProviderRateLimited as limit_exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many authentication attempts",
                headers={"Retry-After": "60"},
            ) from limit_exc


async def get_current_user(
    token: Annotated[str | None, Depends(oauth2_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> User:
    """Validate an access token and resolve its subject to an account."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if token is None:
        raise unauthorized
    try:
        claims = decode_token(token, settings, "access")
    except InvalidToken as exc:
        raise unauthorized from exc
    user = await UserRepository().get_by_id(session, claims.user_id)
    if user is None:
        raise unauthorized
    return user


async def get_current_active_user(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Reject disabled accounts with 403 after their token was authenticated."""
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is inactive")
    return user


async def require_authenticated_user(
    user: Annotated[User, Depends(get_current_active_user)],
) -> User:
    """Reusable dependency for routes that require an active authenticated account."""
    return user
