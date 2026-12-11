"""Validated application configuration loaded from environment variables."""

import secrets
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings; external provider credentials are optional."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", env_ignore_empty=True, extra="ignore"
    )

    app_name: str = "Travel AI Agent"
    environment: Literal["development", "testing", "production"] = "development"
    debug: bool = False
    api_version: str = "v1"
    secret_key: SecretStr = SecretStr("development-only-change-me")
    database_url: str = "postgresql+asyncpg://travel:travel@localhost:5432/travel"
    test_database_url: str = (
        "postgresql+asyncpg://travel_test:travel_test@localhost:5433/travel_test"
    )
    jwt_secret_key: SecretStr = Field(default_factory=lambda: SecretStr(secrets.token_urlsafe(48)))
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_audience: str | None = None
    access_token_expire_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=30)
    auth_rate_limit_per_minute: int = Field(default=10, ge=1, le=1000)
    ai_rate_limit_per_minute: int = Field(default=15, ge=1, le=1000)
    search_rate_limit_per_minute: int = Field(default=30, ge=1, le=2000)
    verification_rate_limit_per_minute: int = Field(default=20, ge=1, le=1000)
    booking_rate_limit_per_minute: int = Field(default=5, ge=1, le=500)
    payment_rate_limit_per_minute: int = Field(default=10, ge=1, le=500)
    memory_rate_limit_per_minute: int = Field(default=20, ge=1, le=1000)
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str | None = None
    celery_task_default_queue: str = "default"
    background_tasks_enabled: bool = True
    celery_worker_concurrency: int = Field(default=2, ge=1, le=64)
    background_task_soft_time_limit: int = Field(default=240, ge=30, le=3600)
    background_task_hard_time_limit: int = Field(default=300, ge=60, le=7200)
    redis_socket_timeout: float = Field(default=3.0, gt=0, le=60)
    redis_max_connections: int = Field(default=50, ge=1, le=500)
    redis_ssl_ca_certs: str | None = None
    groq_api_key: SecretStr | None = None
    groq_model: str = Field(default="openai/gpt-oss-120b", min_length=1, max_length=120)
    groq_timeout_seconds: float = Field(default=30, gt=0, le=120)
    groq_max_retries: int = Field(default=2, ge=0, le=5)
    agent_max_iterations: int = Field(default=5, ge=1, le=12)
    agent_enable_tool_calling: bool = True
    agent_tool_timeout_seconds: float = Field(default=15, gt=0, le=120)
    conversation_memory_enabled: bool = True
    long_term_memory_enabled: bool = True
    conversation_summarization_enabled: bool = True
    memory_extraction_enabled: bool = True
    memory_recent_message_limit: int = Field(default=20, ge=2, le=40)
    memory_max_retrieved_items: int = Field(default=15, ge=0, le=50)
    memory_context_token_budget: int = Field(default=6000, ge=512, le=32000)
    memory_response_token_reserve: int = Field(default=1500, ge=128, le=16000)
    memory_summarization_threshold: int = Field(default=12000, ge=1000, le=100000)
    agent_system_prompt: str = Field(
        default=(
            "You are a careful travel assistant. Give clear, practical travel guidance and ask "
            "concise follow-up questions when essential details are missing. Use registered "
            "tools to verify external facts when available. Never invent flight or hotel "
            "availability, prices, bookings, or confirmations. Clearly label estimates and "
            "state when current information could not be verified. Never claim to book or pay."
        ),
        min_length=20,
        max_length=4000,
    )
    open_meteo_api_key: SecretStr | None = None
    serpapi_api_key: SecretStr | None = None
    opentripmap_api_key: SecretStr | None = None
    restcountries_api_key: SecretStr | None = None
    opensky_client_id: SecretStr | None = None
    opensky_client_secret: SecretStr | None = None
    liteapi_api_key: SecretStr | None = None
    liteapi_base_url: str = "https://api.liteapi.travel/v3.0"
    liteapi_timeout_seconds: float = Field(default=30, gt=0, le=120)
    liteapi_max_results: int = Field(default=50, ge=1, le=5000)
    liteapi_source_mode: Literal["sandbox", "live"] = "sandbox"
    liteapi_sandbox_booking_enabled: bool = False
    payment_provider: Literal["mock", "razorpay"] = "mock"
    razorpay_key_id: SecretStr | None = None
    razorpay_key_secret: SecretStr | None = None
    razorpay_webhook_secret: SecretStr | None = None
    razorpay_base_url: str = "https://api.razorpay.com/v1"
    razorpay_currency: str = Field(default="INR", pattern=r"^[A-Za-z]{3}$")
    razorpay_test_mode: bool = True
    duffel_api_token: SecretStr | None = None
    duffel_base_url: str = "https://api.duffel.com"
    duffel_api_version: Literal["v2"] = "v2"
    duffel_timeout_seconds: float = Field(default=30, gt=0, le=120)
    flight_provider: Literal["mock", "serpapi", "duffel"] = "mock"
    hotel_provider: Literal["mock", "liteapi"] = "mock"
    weather_provider: Literal["mock", "open_meteo"] = "mock"
    geocoding_provider: Literal["mock", "nominatim"] = "mock"
    attractions_provider: Literal["mock", "opentripmap"] = "mock"
    holidays_provider: Literal["mock", "nager_date"] = "mock"
    nominatim_user_agent: str = Field(default="TravelAIAgent/1.0", min_length=3, max_length=200)
    weather_cache_ttl_seconds: int = Field(default=900, ge=0, le=86400)
    geocoding_cache_ttl_seconds: int = Field(default=86400, ge=0, le=604800)
    attractions_cache_ttl_seconds: int = Field(default=86400, ge=0, le=604800)
    holidays_cache_ttl_seconds: int = Field(default=86400, ge=0, le=31536000)
    nominatim_contact: str | None = None
    use_mock_providers: bool = True
    provider_use_case: Literal["development", "non_commercial", "commercial"] = "development"
    provider_timeout_seconds: float = Field(default=10, gt=0, le=120)
    provider_connect_timeout_seconds: float = Field(default=5, gt=0, le=60)
    provider_max_connections: int = Field(default=50, ge=1, le=500)
    provider_max_keepalive_connections: int = Field(default=20, ge=0, le=200)
    provider_max_retries: int = Field(default=2, ge=0, le=5)
    provider_cache_ttl_seconds: int = Field(default=900, ge=0, le=86400)
    provider_use_redis_cache: bool = False
    nominatim_base_url: str = "https://nominatim.openstreetmap.org"
    overpass_base_url: str = "https://overpass-api.de/api/interpreter"
    open_meteo_base_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_geocoding_base_url: str = "https://geocoding-api.open-meteo.com"
    opentripmap_base_url: str = "https://api.opentripmap.com/0.1"
    osrm_base_url: str = "https://router.project-osrm.org"
    opensky_base_url: str = "https://opensky-network.org/api"
    restcountries_base_url: str = "https://api.restcountries.com/countries/v5"
    nager_date_base_url: str = "https://date.nager.at"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    serpapi_base_url: str = "https://serpapi.com/search.json"
    cors_origins: list[str] = Field(default_factory=list)
    allowed_hosts: list[str] = Field(default_factory=lambda: ["*"])
    max_request_body_bytes: int = Field(default=1_000_000, ge=1024, le=20_000_000)
    max_provider_response_bytes: int = Field(default=2_000_000, ge=1024, le=20_000_000)
    docs_enabled: bool | None = None
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1, le=300)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("groq_model")
    @classmethod
    def validate_groq_model(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("GROQ_MODEL must not be empty")
        return value

    @field_validator("duffel_api_token", mode="before")
    @classmethod
    def normalize_duffel_token(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("liteapi_api_key", mode="before")
    @classmethod
    def normalize_liteapi_key(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "razorpay_key_id", "razorpay_key_secret", "razorpay_webhook_secret", mode="before"
    )
    @classmethod
    def normalize_razorpay_secrets(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("razorpay_base_url")
    @classmethod
    def validate_razorpay_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith("https://"):
            raise ValueError("RAZORPAY_BASE_URL must use HTTPS")
        return value

    @field_validator("liteapi_base_url")
    @classmethod
    def validate_liteapi_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("https://", "http://")):
            raise ValueError("LITEAPI_BASE_URL must be an absolute HTTP(S) URL")
        return value

    @field_validator("duffel_base_url")
    @classmethod
    def validate_duffel_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("https://", "http://")):
            raise ValueError("DUFFEL_BASE_URL must be an absolute HTTP(S) URL")
        return value

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.memory_response_token_reserve >= self.memory_context_token_budget:
            raise ValueError(
                "MEMORY_RESPONSE_TOKEN_RESERVE must be smaller than MEMORY_CONTEXT_TOKEN_BUDGET"
            )
        if self.environment == "production":
            if not self.allowed_hosts or "*" in self.allowed_hosts:
                raise ValueError("ALLOWED_HOSTS must list explicit production hostnames")
            if "*" in self.cors_origins:
                raise ValueError("CORS_ORIGINS must not contain a wildcard in production")
            if any(urlsplit(origin).scheme != "https" for origin in self.cors_origins):
                raise ValueError("CORS_ORIGINS must use HTTPS in production")
            for name, value in (
                ("REDIS_URL", self.redis_url),
                ("CELERY_BROKER_URL", self.celery_broker_url),
            ):
                parsed = urlsplit(value)
                if parsed.scheme != "rediss" or not parsed.password:
                    raise ValueError(
                        f"{name} must use TLS and configured authentication in production"
                    )
            for name, value in (
                ("DUFFEL_BASE_URL", self.duffel_base_url),
                ("LITEAPI_BASE_URL", self.liteapi_base_url),
                ("RAZORPAY_BASE_URL", self.razorpay_base_url),
                ("NOMINATIM_BASE_URL", self.nominatim_base_url),
                ("OVERPASS_BASE_URL", self.overpass_base_url),
                ("OPEN_METEO_BASE_URL", self.open_meteo_base_url),
                ("OPEN_METEO_GEOCODING_BASE_URL", self.open_meteo_geocoding_base_url),
                ("OPENTRIPMAP_BASE_URL", self.opentripmap_base_url),
                ("OSRM_BASE_URL", self.osrm_base_url),
                ("OPENSKY_BASE_URL", self.opensky_base_url),
                ("RESTCOUNTRIES_BASE_URL", self.restcountries_base_url),
                ("NAGER_DATE_BASE_URL", self.nager_date_base_url),
                ("GROQ_BASE_URL", self.groq_base_url),
                ("SERPAPI_BASE_URL", self.serpapi_base_url),
            ):
                if urlsplit(value).scheme != "https":
                    raise ValueError(f"{name} must use HTTPS in production")
            if self.liteapi_sandbox_booking_enabled:
                raise ValueError("LITEAPI_SANDBOX_BOOKING_ENABLED must be false in production")
            secret = self.secret_key.get_secret_value()
            if secret == "development-only-change-me" or secret.startswith("replace-with-"):
                raise ValueError("SECRET_KEY must be set to a secure value in production")
            if len(secret) < 32:
                raise ValueError("SECRET_KEY must contain at least 32 characters in production")
            jwt_secret = self.jwt_secret_key.get_secret_value()
            if (
                "jwt_secret_key" not in self.model_fields_set
                or len(jwt_secret) < 32
                or len(set(jwt_secret)) < 12
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must be explicitly set to a strong secret "
                    "of at least 32 characters"
                )
            if jwt_secret.startswith("replace-with-"):
                raise ValueError("JWT_SECRET_KEY must not use a placeholder value")
            if self.debug:
                raise ValueError("DEBUG must be false in production")
            if self.database_url == "postgresql+asyncpg://travel:travel@localhost:5432/travel":
                raise ValueError("DATABASE_URL must be set to a production database in production")
            if self.use_mock_providers:
                raise ValueError("USE_MOCK_PROVIDERS must be false in production")
            if self.provider_use_case == "development":
                raise ValueError("PROVIDER_USE_CASE must be explicit in production")
        if self.payment_provider == "razorpay":
            key_id = self.razorpay_key_id.get_secret_value() if self.razorpay_key_id else ""
            if self.razorpay_test_mode and key_id and not key_id.startswith("rzp_test_"):
                raise ValueError("Test mode requires a Razorpay test key ID")
            if not self.razorpay_test_mode and key_id and not key_id.startswith("rzp_live_"):
                raise ValueError("Live mode requires an explicitly configured Razorpay live key ID")
        return self

    @property
    def show_docs(self) -> bool:
        """Return whether interactive API documentation should be exposed."""
        return (
            self.docs_enabled if self.docs_enabled is not None else self.environment != "production"
        )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
