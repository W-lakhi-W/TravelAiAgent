"""HTTP request size, security header, and operation rate-limit middleware."""

from __future__ import annotations

import hashlib
import logging
import re
from time import perf_counter
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.auth.tokens import InvalidToken, decode_token
from app.core.config import Settings
from app.core.logging import request_id_context
from app.providers.cache import LocalRequestLimiter
from app.providers.errors import ProviderRateLimited

logger = logging.getLogger(__name__)


class RequestSecurityMiddleware:
    """Bound API request bodies, add security headers, and rate-limit expensive routes."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self._fallback_limiter = LocalRequestLimiter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = self._request_id(scope)
        context_token = request_id_context.set(request_id)
        started = perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers", []))
                if not any(key.lower() == b"x-request-id" for key, _ in headers):
                    headers.append((b"x-request-id", request_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self._dispatch(scope, receive, send_with_request_id)
        finally:
            logger.info(
                "HTTP request completed",
                extra={
                    "method": scope.get("method", ""),
                    "path": scope.get("path", ""),
                    "status_code": status_code,
                    "duration_ms": max(0, round((perf_counter() - started) * 1000)),
                },
            )
            request_id_context.reset(context_token)

    @staticmethod
    def _request_id(scope: Scope) -> str:
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        candidate = headers.get(b"x-request-id", b"").decode("ascii", errors="ignore")
        if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", candidate):
            return candidate
        return uuid4().hex

    async def _dispatch(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > self.settings.max_request_body_bytes:
                    await self._reject(scope, receive, send, 413, "request_too_large")
                    return
            except ValueError:
                await self._reject(scope, receive, send, 400, "invalid_content_length")
                return

        messages: list[Message] = []
        body_size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] == "http.disconnect":
                return
            if message["type"] == "http.request":
                body_size += len(message.get("body", b""))
                if body_size > self.settings.max_request_body_bytes:
                    await self._reject(scope, receive, send, 413, "request_too_large")
                    return
                if not message.get("more_body", False):
                    break

        async def replay_receive() -> Message:
            if messages:
                return messages.pop(0)
            return await receive()

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                names = {key.lower() for key, _ in headers}
                safe_headers = (
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                    (b"cross-origin-resource-policy", b"same-origin"),
                )
                if self.settings.environment == "production":
                    safe_headers += ((b"strict-transport-security", b"max-age=31536000"),)
                headers.extend((key, value) for key, value in safe_headers if key not in names)
                message["headers"] = headers
            await send(message)

        if self.settings.environment != "testing":
            limited = await self._check_rate_limit(request)
            if limited:
                await JSONResponse(
                    {"error": {"code": "rate_limited", "message": "Too many requests"}},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )(scope, replay_receive, send_with_security_headers)
                return
        await self.app(scope, replay_receive, send_with_security_headers)

    async def _check_rate_limit(self, request: Request) -> bool:
        operation = self._operation(request.url.path)
        if operation is None:
            return False
        limit = getattr(self.settings, f"{operation}_rate_limit_per_minute")
        identity = self._identity(request)
        limiter = getattr(request.app.state, "api_rate_limiter", None)
        try:
            if limiter is None:
                limiter = self._fallback_limiter
            await limiter.wait(f"api:{operation}:{identity}", 0, ((limit, 60),))
            return False
        except ProviderRateLimited:
            return True
        except Exception as exc:
            logger.warning(
                "Rate limiter unavailable; applying process-local limit",
                extra={"failure": type(exc).__name__, "operation": operation},
            )
            try:
                await self._fallback_limiter.wait(f"api:{operation}:{identity}", 0, ((limit, 60),))
                return False
            except ProviderRateLimited:
                return True

    def _identity(self, request: Request) -> str:
        authorization = request.headers.get("authorization", "")
        scheme, _, token = authorization.partition(" ")
        if scheme.casefold() == "bearer" and token:
            try:
                claims = decode_token(token, self.settings, "access")
                return f"user:{claims.user_id}"
            except InvalidToken:
                pass
        direct_ip = request.client.host if request.client else "unknown"
        digest = hashlib.sha256(direct_ip.encode()).hexdigest()[:24]
        return f"ip:{digest}"

    @staticmethod
    def _operation(path: str) -> str | None:
        if path.startswith(("/api/v1/ai/", "/api/v1/trips/")):
            return "ai"
        if path in {"/api/v1/flights/search", "/api/v1/hotels/search"} or path.startswith(
            "/api/v1/travel/"
        ):
            return "search"
        if "/verify" in path or path.startswith("/api/v1/price-verifications"):
            return "verification"
        if "/bookings" in path or path.startswith("/api/v1/passengers"):
            return "booking"
        if "/payments" in path:
            return "payment"
        if path.startswith("/api/v1/memory"):
            return "memory"
        return None

    async def _reject(
        self, scope: Scope, receive: Receive, send: Send, status_code: int, code: str
    ) -> None:
        headers = {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cross-Origin-Resource-Policy": "same-origin",
        }
        if self.settings.environment == "production":
            headers["Strict-Transport-Security"] = "max-age=31536000"
        response = JSONResponse(
            {"error": {"code": code, "message": "Request body exceeds allowed limits"}},
            status_code=status_code,
            headers=headers,
        )
        await response(scope, receive, send)
