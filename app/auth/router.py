"""Versioned registration, login, refresh, logout, and profile routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    enforce_auth_rate_limit,
    get_auth_settings,
    require_authenticated_user,
)
from app.auth.schemas import LogoutResponse, RefreshRequest, TokenResponse
from app.auth.service import AuthService, DuplicateAccount, InvalidCredentials, InvalidRefresh
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import User
from app.schemas.travel import UserCreate, UserRead

router = APIRouter(prefix="/auth", tags=["authentication"])
RateLimited = Annotated[None, Depends(enforce_auth_rate_limit)]


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register(
    payload: UserCreate,
    _: RateLimited,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> User:
    service = AuthService(settings)
    try:
        return await service.register(
            session,
            email=payload.email,
            password=payload.password.get_secret_value(),
            full_name=payload.full_name,
        )
    except DuplicateAccount as exc:
        raise HTTPException(status_code=409, detail="Account could not be registered") from exc


@router.post("/login", response_model=TokenResponse)
async def login(
    _: RateLimited,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    username: Annotated[str | None, Form(max_length=320)] = None,
    email: Annotated[str | None, Form(max_length=320)] = None,
    password: Annotated[str, Form(max_length=128)] = "",
) -> TokenResponse:
    normalized_email = (email or username or "").strip().casefold()
    try:
        return await AuthService(settings).login(session, email=normalized_email, password=password)
    except InvalidCredentials as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    payload: RefreshRequest,
    _: RateLimited,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> TokenResponse:
    try:
        return await AuthService(settings).refresh(session, payload.refresh_token)
    except InvalidRefresh as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    payload: RefreshRequest,
    _: RateLimited,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> LogoutResponse:
    await AuthService(settings).logout(session, payload.refresh_token)
    return LogoutResponse()


@router.get("/me", response_model=UserRead)
async def read_me(
    user: Annotated[User, Depends(require_authenticated_user)],
) -> User:
    return user
