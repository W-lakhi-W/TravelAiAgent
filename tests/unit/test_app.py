"""Tests for application endpoints, configuration, and errors."""

import pytest
from fastapi import Query
from pydantic import ValidationError

from app.core.config import Settings


def test_root_endpoint(client) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_endpoint(client) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_liveness_endpoint_does_not_depend_on_services(client) -> None:
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_checks_database_and_reports_disabled_redis(client) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "dependencies": {"postgres": "ok", "redis": "not_required"},
    }


def test_versioned_router(client) -> None:
    response = client.get("/api/v1/")
    assert response.status_code == 200
    assert response.json() == {"api": "v1", "status": "ok"}


def test_docs_enabled_in_development_and_disabled_in_production() -> None:
    assert Settings(environment="development").show_docs is True
    assert (
        Settings(
            environment="production",
            secret_key="a" * 32,
            jwt_secret_key="b7Kp4Zx1Qv9mR2s8Tn6cW3y5Hj0fLdUaEeGiOkPc",
            database_url="postgresql+asyncpg://user:pass@db.example.com/travel",
            redis_url="rediss://cache_user:cache_password@redis.example.com:6379/0",
            celery_broker_url="rediss://broker_user:broker_password@redis.example.com:6379/1",
            allowed_hosts=["api.example.com"],
            cors_origins=["https://client.example.com"],
            use_mock_providers=False,
            provider_use_case="non_commercial",
            debug=False,
            _env_file=None,
        ).show_docs
        is False
    )


def test_production_rejects_insecure_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="production", _env_file=None)


def test_production_requires_explicit_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            environment="production",
            secret_key="a" * 48,
            database_url="postgresql+asyncpg://user:pass@db.example.com/travel",
            redis_url="rediss://cache_user:cache_password@redis.example.com:6379/0",
            celery_broker_url="rediss://broker_user:broker_password@redis.example.com:6379/1",
            allowed_hosts=["api.example.com"],
            cors_origins=["https://client.example.com"],
            use_mock_providers=False,
            provider_use_case="non_commercial",
            debug=False,
            _env_file=None,
        )


def test_production_rejects_development_database_url() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="production", secret_key="a" * 32, _env_file=None)


def test_unknown_route_returns_consistent_error(client) -> None:
    response = client.get("/missing")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "http_error"


def test_validation_error_returns_consistent_json(client) -> None:
    async def endpoint(required: int = Query(...)) -> dict[str, int]:
        return {"required": required}

    client.app.add_api_route("/test-validation", endpoint, methods=["GET"])
    response = client.get("/test-validation")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_provider_failure_returns_consistent_json(client) -> None:
    from app.providers.errors import ProviderUnavailable

    async def endpoint() -> dict[str, str]:
        raise ProviderUnavailable("mock", "No live data")

    client.app.add_api_route("/test-provider-error", endpoint, methods=["GET"])
    response = client.get("/test-provider-error")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "provider_unavailable"
    assert "No live data" not in response.text


def test_settings_reject_invalid_environment() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="staging")  # type: ignore[arg-type]


def test_blank_optional_credentials_remain_unset(tmp_path, monkeypatch) -> None:
    for key in ("GROQ_API_KEY", "SERPAPI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    example = tmp_path / "blank-credentials.env"
    example.write_text("GROQ_API_KEY=\nSERPAPI_API_KEY=\n", encoding="utf-8")
    settings = Settings(_env_file=example)
    assert settings.groq_api_key is None
    assert settings.serpapi_api_key is None
