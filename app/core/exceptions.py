"""Shared application exceptions and HTTP error response handling."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.providers.errors import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderError,
    ProviderNotFoundError,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    ProviderValidationError,
)


class AppError(Exception):
    """Base exception for expected application errors."""

    def __init__(self, message: str, *, code: str = "application_error", status_code: int = 400):
        self.message = message
        self.code = code
        self.status_code = status_code
        super().__init__(message)


def register_exception_handlers(app: FastAPI) -> None:
    """Register consistent JSON responses for expected and unexpected errors."""

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(ProviderError)
    async def provider_error_handler(_: Request, exc: ProviderError) -> JSONResponse:
        if isinstance(exc, ProviderRateLimited):
            code, status = "provider_rate_limited", 429
        elif isinstance(exc, ProviderAuthenticationError):
            code, status = "provider_authentication_error", 503
        elif isinstance(exc, ProviderConfigurationError):
            code, status = "provider_configuration_error", 503
        elif isinstance(exc, ProviderValidationError):
            code, status = "provider_validation_error", 422
        elif isinstance(exc, ProviderNotFoundError):
            code, status = "provider_resource_not_found", 404
        elif isinstance(exc, ProviderTimeout):
            code, status = "provider_timeout", 504
        elif isinstance(exc, ProviderUnavailable):
            code, status = "provider_unavailable", 503
        else:
            code, status = "provider_error", 502
        return JSONResponse(
            status_code=status,
            content={
                "error": {
                    "code": code,
                    "message": "External information could not be verified right now",
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": "http_error", "message": detail}},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"field": ".".join(map(str, error["loc"])), "message": error["msg"]}
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed",
                    "details": details,
                }
            },
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, __: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": {"code": "internal_error", "message": "An unexpected error occurred"}
            },
        )
