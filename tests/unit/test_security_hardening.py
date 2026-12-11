"""Security regressions for production settings, request bounds, JWT audience, and providers."""

import uuid

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.tokens import InvalidToken, create_access_token, decode_token
from app.core.config import Settings
from app.core.middleware import RequestSecurityMiddleware
from app.providers.errors import ProviderRateLimited, ProviderResponseError
from app.providers.http import JsonProvider


def _production_settings(**overrides) -> Settings:
    values = {
        "environment": "production",
        "secret_key": "s" * 48,
        "jwt_secret_key": "B7Kp4Zx1Qv9mR2s8Tn6cW3y5Hj0fLdUaEeGiOkPc",
        "database_url": "postgresql+asyncpg://user:password@db.example.com/travel",
        "redis_url": "rediss://cache_user:cache_password@redis.example.com:6379/0",
        "celery_broker_url": "rediss://broker_user:broker_password@redis.example.com:6379/1",
        "use_mock_providers": False,
        "provider_use_case": "non_commercial",
        "allowed_hosts": ["api.example.com"],
        "cors_origins": ["https://client.example.com"],
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


def test_production_requires_tls_authenticated_redis_and_explicit_origins():
    _production_settings()
    with pytest.raises(ValidationError, match="REDIS_URL"):
        _production_settings(redis_url="redis://redis.example.com:6379/0")
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        _production_settings(cors_origins=["*"])
    with pytest.raises(ValidationError, match="ALLOWED_HOSTS"):
        _production_settings(allowed_hosts=["*"])
    with pytest.raises(ValidationError, match="DUFFEL_BASE_URL"):
        _production_settings(duffel_base_url="http://provider.example.com")


def test_optional_jwt_audience_is_signed_and_enforced():
    settings = Settings(_env_file=None, jwt_audience="travel-api")
    token, _ = create_access_token(uuid.uuid4(), settings)
    assert decode_token(token, settings, "access").token_type == "access"
    with pytest.raises(InvalidToken):
        decode_token(token, Settings(_env_file=None, jwt_audience="other-api"), "access")


def test_api_adds_security_headers_and_rejects_oversized_body(client: TestClient):
    health = client.get("/health")
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert len(health.headers["x-request-id"]) == 32
    response = client.post("/api/v1/ai/chat", content=b"x" * 1_000_001)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_provider_response_body_is_bounded():
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{" + b" " * 40 + b"}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = JsonProvider("test", client, max_response_bytes=32)
        with pytest.raises(ProviderResponseError, match="size"):
            await provider.request_json("GET", "https://provider.example/data")


def test_rate_limiter_returns_429_for_expensive_authenticated_route():
    class Limited:
        async def wait(self, *_args, **_kwargs):
            raise ProviderRateLimited("api", "limited")

    app = FastAPI()
    app.state.api_rate_limiter = Limited()
    app.add_middleware(RequestSecurityMiddleware, settings=Settings(_env_file=None))

    @app.get("/api/v1/ai/chat")
    async def endpoint():
        return {"ok": True}

    with TestClient(app) as client:
        response = client.get("/api/v1/ai/chat")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"


def test_rate_limiter_falls_back_to_local_limit_when_redis_fails():
    class Unavailable:
        async def wait(self, *_args, **_kwargs):
            raise OSError("redis connection unavailable")

    app = FastAPI()
    app.state.api_rate_limiter = Unavailable()
    app.add_middleware(RequestSecurityMiddleware, settings=Settings(_env_file=None))

    @app.get("/api/v1/ai/chat")
    async def endpoint():
        return {"ok": True}

    with TestClient(app) as client:
        response = client.get("/api/v1/ai/chat")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_production_responses_include_hsts():
    app = FastAPI()
    app.add_middleware(RequestSecurityMiddleware, settings=_production_settings())

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    with TestClient(app) as client:
        response = client.get("/health")
    assert response.headers["strict-transport-security"] == "max-age=31536000"
