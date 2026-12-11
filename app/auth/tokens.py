"""JWT access and refresh token encoding, validation, and hashing."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.core.config import Settings

ISSUER = "travel-ai-agent"


class InvalidToken(ValueError):
    """Raised when a JWT is invalid, expired, or used for the wrong purpose."""


@dataclass(frozen=True)
class TokenClaims:
    user_id: uuid.UUID
    jti: str
    expires_at: datetime
    token_type: str
    family_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    refresh_jti: str
    family_id: uuid.UUID
    refresh_expires_at: datetime


def _encode(payload: dict, settings: Settings) -> str:
    return jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
        headers={"typ": "JWT"},
    )


def create_access_token(user_id: uuid.UUID, settings: Settings) -> tuple[str, datetime]:
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": str(user_id),
        "token_type": "access",
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": expires_at,
        "iss": ISSUER,
    }
    if settings.jwt_audience:
        payload["aud"] = settings.jwt_audience
    token = _encode(payload, settings)
    return token, expires_at


def create_refresh_token(
    user_id: uuid.UUID,
    family_id: uuid.UUID,
    settings: Settings,
) -> tuple[str, str, datetime]:
    now = datetime.now(UTC)
    expires_at = now + timedelta(days=settings.refresh_token_expire_days)
    jti = str(uuid.uuid4())
    payload = {
        "sub": str(user_id),
        "token_type": "refresh",
        "jti": jti,
        "family_id": str(family_id),
        "iat": now,
        "exp": expires_at,
        "iss": ISSUER,
    }
    if settings.jwt_audience:
        payload["aud"] = settings.jwt_audience
    token = _encode(payload, settings)
    return token, jti, expires_at


def create_token_pair(
    user_id: uuid.UUID, settings: Settings, family_id: uuid.UUID | None = None
) -> TokenPair:
    family = family_id or uuid.uuid4()
    access, _ = create_access_token(user_id, settings)
    refresh, jti, expires_at = create_refresh_token(user_id, family, settings)
    return TokenPair(access, refresh, jti, family, expires_at)


def decode_token(token: str, settings: Settings, expected_type: str) -> TokenClaims:
    """Validate signature, fixed algorithm, issuer, required claims, and token purpose."""
    try:
        decode_options: dict[str, Any] = {
            "require": ["sub", "token_type", "jti", "iat", "exp", "iss"],
            "verify_iat": True,
        }
        if settings.jwt_audience is None:
            decode_options["verify_aud"] = False
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            issuer=ISSUER,
            audience=settings.jwt_audience,
            options=decode_options,
        )
        if payload["token_type"] != expected_type:
            raise InvalidToken("Wrong token type")
        user_id = uuid.UUID(payload["sub"])
        token_id = uuid.UUID(payload["jti"])
        issued_at = datetime.fromtimestamp(payload["iat"], UTC)
        expires_at = datetime.fromtimestamp(payload["exp"], UTC)
        if issued_at > datetime.now(UTC) + timedelta(seconds=30) or expires_at <= issued_at:
            raise InvalidToken("Invalid token time claims")
        family_id = uuid.UUID(payload["family_id"]) if expected_type == "refresh" else None
        if expected_type == "refresh" and "family_id" not in payload:
            raise InvalidToken("Missing token family")
        return TokenClaims(user_id, str(token_id), expires_at, expected_type, family_id)
    except InvalidToken:
        raise
    except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise InvalidToken("Invalid token") from exc


def hash_refresh_token(token: str) -> str:
    """Hash a high-entropy signed refresh token before database storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
