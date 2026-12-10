"""Razorpay order, payment, refund, and signature operations."""

import base64
import hashlib
import hmac
import re
from typing import Any

from app.providers.errors import (
    ProviderConfigurationError,
    ProviderOutcomeUnknown,
    ProviderResponseError,
)
from app.providers.http import JsonProvider


class RazorpayProvider(JsonProvider):
    """Async Razorpay adapter using the application's shared HTTP client."""

    def __init__(
        self,
        client: Any,
        *,
        base_url: str,
        key_id: str,
        key_secret: str,
        webhook_secret: str | None,
        test_mode: bool = True,
        timeout_seconds: float = 20,
        **kwargs: Any,
    ) -> None:
        super().__init__("razorpay", client, **kwargs)
        if test_mode and not key_id.startswith("rzp_test_"):
            raise ProviderConfigurationError("razorpay", "Test mode requires a test key ID")
        if not test_mode and not key_id.startswith("rzp_live_"):
            raise ProviderConfigurationError("razorpay", "Live mode requires a live key ID")
        self.base_url = base_url.rstrip("/")
        self.key_id = key_id
        self.key_secret = key_secret
        self.webhook_secret = webhook_secret
        self.timeout_seconds = timeout_seconds
        basic = base64.b64encode(f"{key_id}:{key_secret}".encode()).decode("ascii")
        self.headers = {
            "Authorization": f"Basic {basic}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: dict[str, str]
    ) -> dict[str, Any]:
        payload = await self.request_json(
            "POST",
            f"{self.base_url}/orders",
            body={"amount": amount, "currency": currency, "receipt": receipt, "notes": notes},
            headers=self.headers,
            retry_post=False,
            timeout=self.timeout_seconds,
        )
        if (
            not isinstance(payload, dict)
            or not payload.get("id")
            or payload.get("amount") != amount
            or payload.get("currency") != currency
            or payload.get("status") != "created"
        ):
            raise ProviderOutcomeUnknown("razorpay", "Razorpay order response was ambiguous")
        return payload

    async def fetch_payment(self, payment_id: str) -> dict[str, Any]:
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/payments/{payment_id}",
            headers=self.headers,
            timeout=self.timeout_seconds,
        )
        if not isinstance(payload, dict) or payload.get("id") != payment_id:
            raise ProviderResponseError("razorpay", "Razorpay payment response was invalid")
        return payload

    async def fetch_order(self, order_id: str) -> dict[str, Any]:
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/orders/{order_id}",
            headers=self.headers,
            timeout=self.timeout_seconds,
        )
        if not isinstance(payload, dict) or payload.get("id") != order_id:
            raise ProviderResponseError("razorpay", "Razorpay order response was invalid")
        return payload

    async def fetch_order_payments(self, order_id: str) -> list[dict[str, Any]]:
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/orders/{order_id}/payments",
            headers=self.headers,
            timeout=self.timeout_seconds,
        )
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise ProviderResponseError("razorpay", "Razorpay order payments response was invalid")
        return items

    async def create_refund(self, *, payment_id: str, amount: int, receipt: str) -> dict[str, Any]:
        payload = await self.request_json(
            "POST",
            f"{self.base_url}/payments/{payment_id}/refund",
            body={"amount": amount, "receipt": receipt},
            headers=self.headers,
            retry_post=False,
            timeout=self.timeout_seconds,
        )
        if (
            not isinstance(payload, dict)
            or not payload.get("id")
            or payload.get("payment_id") != payment_id
            or payload.get("amount") != amount
        ):
            raise ProviderOutcomeUnknown("razorpay", "Razorpay refund response was ambiguous")
        return payload

    async def fetch_refund(self, refund_id: str) -> dict[str, Any]:
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/refunds/{refund_id}",
            headers=self.headers,
            timeout=self.timeout_seconds,
        )
        if not isinstance(payload, dict) or payload.get("id") != refund_id:
            raise ProviderResponseError("razorpay", "Razorpay refund response was invalid")
        return payload

    @staticmethod
    def verify_checkout_signature(
        order_id: str, payment_id: str, signature: str, secret: str
    ) -> bool:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", signature):
            return False
        expected = hmac.new(
            secret.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature.lower())

    @staticmethod
    def verify_webhook_signature(raw_body: bytes, signature: str, secret: str) -> bool:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", signature):
            return False
        expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature.lower())
