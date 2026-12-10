"""Authentication workflows and persistent refresh-token rotation."""

from __future__ import annotations

import hmac
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import TokenResponse
from app.auth.tokens import (
    InvalidToken,
    TokenPair,
    create_token_pair,
    decode_token,
    hash_refresh_token,
)
from app.core.config import Settings
from app.db.models import RefreshToken, User
from app.db.repositories import UserRepository
from app.services.security import hash_password, verify_password

_DUMMY_HASH = hash_password("Dummy-credential-check-52!")


class InvalidCredentials(Exception):
    """Generic authentication failure, intentionally independent of account state."""


class DuplicateAccount(Exception):
    """Raised if a normalized email address is already registered."""


class InvalidRefresh(Exception):
    """Generic invalid refresh token result."""


def _transaction(session: AsyncSession):
    return session.begin_nested() if session.in_transaction() else session.begin()


def _token_response(pair: TokenPair, settings: Settings) -> TokenResponse:
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=settings.access_token_expire_minutes * 60,
    )


def _refresh_record(user_id: uuid.UUID, pair: TokenPair) -> RefreshToken:
    return RefreshToken(
        user_id=user_id,
        token_hash=hash_refresh_token(pair.refresh_token),
        jti=pair.refresh_jti,
        family_id=pair.family_id,
        expires_at=pair.refresh_expires_at,
    )


class AuthService:
    """Register users, authenticate credentials, and rotate persistent sessions."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.users = UserRepository()

    async def register(
        self, session: AsyncSession, *, email: str, password: str, full_name: str
    ) -> User:
        try:
            async with _transaction(session):
                if await self.users.get_by_email(session, email):
                    raise DuplicateAccount
                user = await self.users.create(
                    session,
                    email=email,
                    hashed_password=hash_password(password),
                    full_name=full_name,
                )
            return user
        except IntegrityError as exc:
            raise DuplicateAccount from exc

    async def login(self, session: AsyncSession, *, email: str, password: str) -> TokenResponse:
        user = await self.users.get_by_email(session, email)
        stored_hash = user.hashed_password if user else _DUMMY_HASH
        password_matches = verify_password(password, stored_hash)
        if user is None or not password_matches or not user.is_active:
            raise InvalidCredentials

        pair = create_token_pair(user.id, self.settings)
        session.add(_refresh_record(user.id, pair))
        await session.flush()
        return _token_response(pair, self.settings)

    async def refresh(self, session: AsyncSession, raw_token: str) -> TokenResponse:
        try:
            claims = decode_token(raw_token, self.settings, "refresh")
        except InvalidToken as exc:
            raise InvalidRefresh from exc

        reused = False
        inactive = False
        response: TokenResponse | None = None
        now = datetime.now(UTC)
        async with _transaction(session):
            stored = await session.scalar(
                select(RefreshToken).where(RefreshToken.jti == claims.jti).with_for_update()
            )
            if (
                stored is None
                or stored.user_id != claims.user_id
                or stored.family_id != claims.family_id
                or not hmac.compare_digest(stored.token_hash, hash_refresh_token(raw_token))
            ):
                raise InvalidRefresh

            if stored.revoked_at is not None:
                if stored.replaced_by_token_id is not None:
                    family_records = await session.scalars(
                        select(RefreshToken)
                        .where(RefreshToken.family_id == stored.family_id)
                        .with_for_update()
                    )
                    for record in family_records:
                        if record.revoked_at is None:
                            record.revoked_at = now
                    reused = True
                else:
                    raise InvalidRefresh
            elif stored.expires_at <= now:
                raise InvalidRefresh
            else:
                user = await session.get(User, stored.user_id)
                if user is None or not user.is_active:
                    family_records = await session.scalars(
                        select(RefreshToken)
                        .where(RefreshToken.family_id == stored.family_id)
                        .with_for_update()
                    )
                    for record in family_records:
                        if record.revoked_at is None:
                            record.revoked_at = now
                    inactive = True
                else:
                    pair = create_token_pair(user.id, self.settings, stored.family_id)
                    replacement = _refresh_record(user.id, pair)
                    session.add(replacement)
                    await session.flush()
                    stored.revoked_at = now
                    stored.replaced_by_token_id = replacement.id
                    response = _token_response(pair, self.settings)

        if reused or inactive:
            raise InvalidRefresh
        if response is None:
            raise InvalidRefresh
        return response

    async def logout(self, session: AsyncSession, raw_token: str) -> None:
        """Revoke a valid refresh token; invalid/repeated logout remains idempotent."""
        try:
            claims = decode_token(raw_token, self.settings, "refresh")
        except InvalidToken:
            return
        async with _transaction(session):
            stored = await session.scalar(
                select(RefreshToken).where(RefreshToken.jti == claims.jti).with_for_update()
            )
            if (
                stored is not None
                and stored.user_id == claims.user_id
                and stored.family_id == claims.family_id
                and hmac.compare_digest(stored.token_hash, hash_refresh_token(raw_token))
                and stored.revoked_at is None
            ):
                stored.revoked_at = datetime.now(UTC)
