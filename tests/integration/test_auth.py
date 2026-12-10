"""End-to-end authentication tests using only the isolated PostgreSQL test database."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.auth.ownership import require_owned_resource
from app.auth.service import AuthService, InvalidCredentials, InvalidRefresh
from app.auth.tokens import InvalidToken, create_access_token, decode_token, hash_refresh_token
from app.core.config import Settings
from app.db.models import RefreshToken, Trip, User
from app.db.repositories import UserRepository
from app.services.security import hash_password, verify_password

GOOD_PASSWORD = "Good-password-52!"


def unique_email() -> str:
    return f"auth-{uuid.uuid4().hex}@example.com"


def test_register_duplicate_validation_and_safe_response(client) -> None:
    email = unique_email()
    payload = {"email": email.upper(), "password": GOOD_PASSWORD, "full_name": "Test User"}
    response = client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 201
    assert response.json()["email"] == email
    assert "hashed_password" not in response.json()
    assert client.post("/api/v1/auth/register", json=payload).status_code == 409
    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": "not-an-email", "password": GOOD_PASSWORD, "full_name": "Bad"},
        ).status_code
        == 422
    )
    weak = client.post(
        "/api/v1/auth/register",
        json={"email": unique_email(), "password": "onlylowercasewords", "full_name": "Bad"},
    )
    assert weak.status_code == 422


def test_login_generic_failures_and_access_protected_me(client) -> None:
    email = unique_email()
    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": GOOD_PASSWORD, "full_name": "Test User"},
        ).status_code
        == 201
    )
    success = client.post("/api/v1/auth/login", data={"username": email, "password": GOOD_PASSWORD})
    assert success.status_code == 200
    tokens = success.json()
    assert tokens["token_type"] == "bearer"
    assert client.get("/api/v1/auth/me").status_code == 401
    profile = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert profile.status_code == 200
    assert profile.json()["email"] == email
    assert "hashed_password" not in profile.json()

    wrong = client.post("/api/v1/auth/login", data={"username": email, "password": "incorrect"})
    unknown = client.post(
        "/api/v1/auth/login", data={"username": unique_email(), "password": "incorrect"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    for token in ("malformed", tokens["refresh_token"]):
        response = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401


def test_refresh_rotation_logout_and_reuse_detection(client) -> None:
    email = unique_email()
    client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": GOOD_PASSWORD, "full_name": "Test User"},
    )
    original = client.post(
        "/api/v1/auth/login", data={"username": email, "password": GOOD_PASSWORD}
    ).json()["refresh_token"]
    rotated = client.post("/api/v1/auth/refresh", json={"refresh_token": original})
    assert rotated.status_code == 200
    current = rotated.json()["refresh_token"]
    assert current != original

    # Reusing an already rotated token revokes every token in that family.
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": original}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": current}).status_code == 401

    fresh = client.post(
        "/api/v1/auth/login", data={"username": email, "password": GOOD_PASSWORD}
    ).json()["refresh_token"]
    assert client.post("/api/v1/auth/logout", json={"refresh_token": fresh}).status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": fresh}).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/logout",
            json={"refresh_token": "malformed-token-value-that-is-long-enough"},
        ).status_code
        == 200
    )


def test_expired_invalid_signature_and_token_type_rejected() -> None:
    settings = Settings(_env_file=None)
    user_id = uuid.uuid4()
    expired = jwt.encode(
        {
            "sub": str(user_id),
            "token_type": "access",
            "jti": str(uuid.uuid4()),
            "iat": datetime.now(UTC) - timedelta(hours=1),
            "exp": datetime.now(UTC) - timedelta(minutes=1),
            "iss": "travel-ai-agent",
        },
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    expired_refresh = jwt.encode(
        {
            "sub": str(user_id),
            "token_type": "refresh",
            "jti": str(uuid.uuid4()),
            "family_id": str(uuid.uuid4()),
            "iat": datetime.now(UTC) - timedelta(hours=1),
            "exp": datetime.now(UTC) - timedelta(minutes=1),
            "iss": "travel-ai-agent",
        },
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    invalid_signature = jwt.encode(
        {
            "sub": str(user_id),
            "token_type": "access",
            "jti": str(uuid.uuid4()),
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(minutes=1),
            "iss": "travel-ai-agent",
        },
        "a-different-secret-that-is-long-enough-for-hs256-signing",
        algorithm=settings.jwt_algorithm,
    )
    for token, expected_type in (
        (expired, "access"),
        (expired_refresh, "refresh"),
        (invalid_signature, "access"),
    ):
        with pytest.raises(InvalidToken):
            decode_token(token, settings, expected_type)
    valid_access, _ = create_access_token(user_id, settings)
    with pytest.raises(InvalidToken):
        decode_token(valid_access, settings, "refresh")


async def test_password_is_argon2_and_inactive_users_cannot_authenticate(db_session) -> None:
    user = await UserRepository().create(
        db_session,
        email=unique_email(),
        hashed_password=hash_password(GOOD_PASSWORD),
        full_name="Inactive User",
    )
    user.is_active = False
    await db_session.flush()
    assert user.hashed_password.startswith("$argon2id$")
    assert verify_password(GOOD_PASSWORD, user.hashed_password)
    with pytest.raises(InvalidCredentials):
        await AuthService(Settings(_env_file=None)).login(
            db_session, email=user.email, password=GOOD_PASSWORD
        )


async def test_owned_resource_helper_hides_another_users_record(db_session) -> None:
    owner = User(
        email=unique_email(),
        hashed_password=hash_password(GOOD_PASSWORD),
        full_name="Owner",
    )
    stranger = User(
        email=unique_email(),
        hashed_password=hash_password(GOOD_PASSWORD),
        full_name="Stranger",
    )
    db_session.add_all([owner, stranger])
    await db_session.flush()
    trip = Trip(
        user_id=owner.id,
        name="Private trip",
        origin="DEL",
        destination="LHR",
        departure_date=datetime(2030, 5, 10).date(),
    )
    db_session.add(trip)
    await db_session.flush()
    assert (
        await require_owned_resource(db_session, model=Trip, resource_id=trip.id, user_id=owner.id)
        == trip
    )
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        await require_owned_resource(
            db_session, model=Trip, resource_id=trip.id, user_id=stranger.id
        )
    assert error.value.status_code == 404


async def test_concurrent_refresh_rotation_revokes_family(db_engine) -> None:
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    settings = Settings(_env_file=None)
    user_id = uuid.uuid4()
    async with factory() as session:
        user = User(
            id=user_id,
            email=unique_email(),
            hashed_password=hash_password(GOOD_PASSWORD),
            full_name="Concurrent User",
        )
        session.add(user)
        await session.commit()
        tokens = await AuthService(settings).login(
            session, email=user.email, password=GOOD_PASSWORD
        )
        await session.commit()

    async def rotate() -> object:
        async with factory() as session:
            try:
                return await AuthService(settings).refresh(session, tokens.refresh_token)
            except InvalidRefresh as exc:
                return exc

    results = await asyncio.gather(rotate(), rotate())
    assert sum(not isinstance(result, InvalidRefresh) for result in results) == 1
    async with factory() as session:
        records = list(
            (
                await session.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id))
            ).all()
        )
        assert records
        assert all(record.revoked_at is not None for record in records)
        assert any(
            record.token_hash == hash_refresh_token(tokens.refresh_token) for record in records
        )
        assert all(record.token_hash != tokens.refresh_token for record in records)
        assert all(len(record.token_hash) == 64 for record in records)
        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()
