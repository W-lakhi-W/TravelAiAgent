"""Shared async HTTP behavior for external provider adapters."""

import asyncio
import hashlib
import json
import logging
import random
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from pydantic import TypeAdapter, ValidationError

from app.providers.cache import AsyncCache, RequestLimiter
from app.providers.errors import (
    ProviderAuthenticationError,
    ProviderError,
    ProviderNotFoundError,
    ProviderOfferExpired,
    ProviderRateLimited,
    ProviderResponseError,
    ProviderTimeout,
    ProviderUnavailable,
)

logger = logging.getLogger(__name__)


class JsonProvider:
    """Request JSON from an injected HTTPX client with safe retries and optional cache."""

    def __init__(
        self,
        name: str,
        client: httpx.AsyncClient,
        *,
        retries: int = 2,
        cache: AsyncCache | None = None,
        limiter: RequestLimiter | None = None,
        max_response_bytes: int = 2_000_000,
    ) -> None:
        self.name = name
        self.client = client
        self.retries = retries
        self.cache = cache
        self.limiter = limiter
        self.max_response_bytes = max_response_bytes

    def validate(self, payload: Any, schema: Any) -> Any:
        """Validate an upstream JSON payload against a Pydantic type."""
        try:
            return TypeAdapter(schema).validate_python(payload)
        except ValidationError:
            logger.warning("Provider payload failed validation", extra={"provider": self.name})
            raise ProviderResponseError(
                self.name, "Provider returned an unexpected response"
            ) from None

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
        form: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        cache_ttl: int = 0,
        limiter_key: str | None = None,
        minimum_interval: float = 0.0,
        quota_windows: tuple[tuple[int, int], ...] = (),
        retry_post: bool = False,
        timeout: float | httpx.Timeout | None = None,
    ) -> Any:
        """Perform a bounded request, cache safe reads, and redact upstream details in logs."""
        normalized_method = method.upper()
        cache_key = None
        if normalized_method == "GET" and self.cache is not None and cache_ttl > 0:
            key_payload = json.dumps([url, params], sort_keys=True, default=str)
            digest = hashlib.sha256(key_payload.encode()).hexdigest()
            cache_key = f"travel:cache:v1:provider:{self.name}:{digest}"
            return await self.cache.get_or_set(
                cache_key,
                cache_ttl,
                lambda: self._request(
                    normalized_method,
                    url,
                    params=params,
                    body=body,
                    form=form,
                    headers=headers,
                    limiter_key=limiter_key,
                    minimum_interval=minimum_interval,
                    quota_windows=quota_windows,
                    retry_post=retry_post,
                    timeout=timeout,
                ),
            )
        return await self._request(
            normalized_method,
            url,
            params=params,
            body=body,
            form=form,
            headers=headers,
            limiter_key=limiter_key,
            minimum_interval=minimum_interval,
            quota_windows=quota_windows,
            retry_post=retry_post,
            timeout=timeout,
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None,
        body: Mapping[str, Any] | None,
        form: Mapping[str, str] | None,
        headers: Mapping[str, str] | None,
        limiter_key: str | None,
        minimum_interval: float,
        quota_windows: tuple[tuple[int, int], ...],
        retry_post: bool,
        timeout: float | httpx.Timeout | None,
    ) -> Any:
        may_retry = method in {"GET", "HEAD", "OPTIONS"} or retry_post
        for attempt in range(self.retries + 1):
            if limiter_key and self.limiter is not None:
                await self.limiter.wait(limiter_key, minimum_interval, quota_windows)
            try:
                async with self.client.stream(
                    method,
                    url,
                    params=params,
                    json=body,
                    data=form,
                    headers=headers,
                    timeout=timeout,
                ) as response:
                    if response.status_code == 429:
                        if attempt < self.retries and may_retry:
                            await asyncio.sleep(self._retry_delay(response, attempt))
                            continue
                        raise ProviderRateLimited(
                            self.name, "Provider rate limit reached", retryable=True
                        )
                    if response.status_code >= 500 and attempt < self.retries and may_retry:
                        await asyncio.sleep(self._backoff(attempt))
                        continue
                    response.raise_for_status()
                    if response.status_code == 204:
                        return None
                    content_type = response.headers.get("content-type", "").split(";", 1)[0]
                    if content_type and not (
                        content_type.strip().lower() == "application/json"
                        or content_type.strip().lower().endswith("+json")
                    ):
                        raise ProviderResponseError(
                            self.name, "Provider returned an unexpected content type"
                        )
                    declared_size = response.headers.get("content-length")
                    if declared_size:
                        try:
                            if int(declared_size) > self.max_response_bytes:
                                raise ProviderResponseError(
                                    self.name, "Provider response exceeded the allowed size"
                                )
                        except ValueError:
                            raise ProviderResponseError(
                                self.name, "Provider returned an invalid response size"
                            ) from None
                    payload = bytearray()
                    async for chunk in response.aiter_bytes():
                        payload.extend(chunk)
                        if len(payload) > self.max_response_bytes:
                            raise ProviderResponseError(
                                self.name, "Provider response exceeded the allowed size"
                            )
                    try:
                        return json.loads(payload)
                    except (ValueError, json.JSONDecodeError):
                        raise ProviderResponseError(
                            self.name, "Provider returned invalid JSON"
                        ) from None
            except httpx.TimeoutException as exc:
                logger.warning(
                    "Provider request timed out",
                    extra={"provider": self.name, "failure": type(exc).__name__},
                )
                if attempt < self.retries and may_retry:
                    await asyncio.sleep(self._backoff(attempt))
                    continue
                raise ProviderTimeout(
                    self.name, "Provider request timed out", retryable=True
                ) from None
            except httpx.TransportError as exc:
                logger.warning(
                    "Provider request failed",
                    extra={"provider": self.name, "failure": type(exc).__name__},
                )
                if attempt < self.retries and may_retry:
                    await asyncio.sleep(self._backoff(attempt))
                    continue
                raise ProviderError(self.name, "Provider request failed", retryable=True) from None
            except httpx.HTTPStatusError as exc:
                logger.warning(
                    "Provider returned an HTTP error",
                    extra={"provider": self.name, "status_code": exc.response.status_code},
                )
                if exc.response.status_code in {401, 403}:
                    raise ProviderAuthenticationError(
                        self.name, "Provider credentials were rejected"
                    ) from None
                if exc.response.status_code == 404:
                    raise ProviderNotFoundError(
                        self.name, "Provider resource was not found"
                    ) from None
                if exc.response.status_code == 408:
                    raise ProviderOfferExpired(
                        self.name, "Provider offer expired or is no longer current"
                    ) from None
                if exc.response.status_code >= 500:
                    raise ProviderUnavailable(
                        self.name, "Provider is temporarily unavailable", retryable=True
                    ) from None
                raise ProviderResponseError(
                    self.name,
                    "Provider rejected the request",
                ) from None
        raise ProviderError(self.name, "Provider request failed", retryable=True)

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(0.25 * (2**attempt) + random.uniform(0, 0.1), 4.0)

    @classmethod
    def _retry_delay(cls, response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return min(max(float(retry_after), 0), 30)
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=UTC)
                    return min(max((retry_at - datetime.now(UTC)).total_seconds(), 0), 30)
                except (TypeError, ValueError):
                    pass
        return cls._backoff(attempt)
