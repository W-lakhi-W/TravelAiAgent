"""Official asynchronous Groq SDK adapter."""

from __future__ import annotations

import logging
from typing import Any

from groq import (
    APIConnectionError,
    APIResponseValidationError,
    APIStatusError,
    APITimeoutError,
    AsyncGroq,
    AuthenticationError,
    GroqError,
    PermissionDeniedError,
    RateLimitError,
)
from pydantic import ValidationError

from app.providers.errors import (
    ProviderError,
    ProviderRateLimited,
    ProviderResponseError,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.providers.schemas import ChatCompletion, ChatMessage, SourceInfo, TokenUsage, ToolCall

logger = logging.getLogger(__name__)


class GroqProvider:
    """Use one app-scoped AsyncGroq client and normalize its responses safely."""

    def __init__(self, client: AsyncGroq | None) -> None:
        self.client = client

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
        max_tokens: int = 800,
    ) -> ChatCompletion:
        """Create a chat completion; tool calls are returned, never executed here."""
        if self.client is None:
            raise ProviderUnavailable("groq", "Groq API credentials are not configured")
        request: dict[str, Any] = {
            "model": model,
            "messages": [self._message_payload(message) for message in messages],
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        if tools:
            request["tools"] = tools
            request["tool_choice"] = "auto"

        try:
            response = await self.client.chat.completions.create(**request)
        except AuthenticationError as exc:
            logger.warning("Groq authentication rejected")
            raise ProviderUnavailable("groq", "Groq credentials were rejected") from exc
        except PermissionDeniedError as exc:
            logger.warning("Groq request was not permitted")
            raise ProviderUnavailable(
                "groq", "Groq credentials do not permit this request"
            ) from exc
        except RateLimitError as exc:
            logger.warning("Groq rate limit reached")
            raise ProviderRateLimited("groq", "Groq rate limit reached", retryable=True) from exc
        except APITimeoutError as exc:
            logger.warning("Groq request timed out")
            raise ProviderTimeout("groq", "Groq request timed out", retryable=True) from exc
        except APIConnectionError as exc:
            logger.warning("Groq connection failed")
            raise ProviderUnavailable("groq", "Groq could not be reached", retryable=True) from exc
        except APIResponseValidationError as exc:
            logger.warning("Groq response failed SDK validation")
            raise ProviderResponseError("groq", "Groq returned an invalid response") from exc
        except APIStatusError as exc:
            logger.warning("Groq returned an HTTP error", extra={"status_code": exc.status_code})
            if exc.status_code in {401, 403}:
                raise ProviderUnavailable("groq", "Groq credentials were rejected") from exc
            if exc.status_code == 429:
                raise ProviderRateLimited(
                    "groq", "Groq rate limit reached", retryable=True
                ) from exc
            if exc.status_code >= 500:
                raise ProviderUnavailable(
                    "groq", "Groq is temporarily unavailable", retryable=True
                ) from exc
            raise ProviderResponseError("groq", "Groq rejected the completion request") from exc
        except GroqError as exc:
            logger.warning("Groq SDK request failed", extra={"failure": type(exc).__name__})
            raise ProviderError("groq", "Groq request failed") from exc

        try:
            if not response.choices:
                raise ProviderResponseError("groq", "Groq returned no completion choices")
            message = response.choices[0].message
            usage = response.usage
            normalized_usage = (
                TokenUsage(
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                )
                if usage is not None
                else None
            )
            tool_calls = [
                ToolCall(
                    id=call.id,
                    name=call.function.name,
                    arguments_json=call.function.arguments,
                )
                for call in (message.tool_calls or [])
            ]
        except ProviderResponseError:
            raise
        except (AttributeError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise ProviderResponseError("groq", "Groq returned a malformed completion") from exc

        return ChatCompletion(
            content=message.content,
            tool_calls=tool_calls,
            model=response.model or model,
            source=SourceInfo(provider="groq", commercial_use="check_terms"),
            usage=normalized_usage,
        )

    @staticmethod
    def _message_payload(message: ChatMessage) -> dict[str, Any]:
        payload: dict[str, Any] = {"role": message.role, "content": message.content}
        if message.name is not None:
            payload["name"] = message.name
        if message.tool_call_id is not None:
            payload["tool_call_id"] = message.tool_call_id
        if message.tool_calls:
            payload["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments_json},
                }
                for call in message.tool_calls
            ]
        return payload
