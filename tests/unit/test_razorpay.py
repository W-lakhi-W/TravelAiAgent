"""Razorpay adapter, signature, and exact currency conversion checks use mocks only."""

import base64
import hashlib
import hmac
import json
from decimal import Decimal

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import AppError
from app.providers.errors import ProviderConfigurationError
from app.providers.razorpay import RazorpayProvider
from app.services.payments import amount_to_minor


def adapter(client, **kwargs):
    return RazorpayProvider(
        client,
        base_url="https://api.razorpay.com/v1",
        key_id="rzp_test_sample",
        key_secret="test-secret",
        webhook_secret="webhook-secret",
        **kwargs,
    )


@pytest.mark.asyncio
async def test_order_request_uses_minor_units_and_basic_auth_without_retry():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"id": "order_test_1", "amount": 10000, "currency": "INR", "status": "created"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await adapter(client, retries=3).create_order(
            amount=10000,
            currency="INR",
            receipt="p_test",
            notes={"payment_id": "local-id"},
        )

    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/v1/orders"
    assert (
        seen[0].headers["Authorization"]
        == "Basic " + base64.b64encode(b"rzp_test_sample:test-secret").decode()
    )
    assert json.loads(seen[0].content)["amount"] == 10000
    assert result["id"] == "order_test_1"


def test_checkout_and_webhook_signatures_use_exact_hmac_inputs():
    checkout_message = b"order_1|pay_1"
    checkout_signature = hmac.new(b"test-secret", checkout_message, hashlib.sha256).hexdigest()
    raw_body = b'{"event":"payment.captured","payload":{}}'
    webhook_signature = hmac.new(b"webhook-secret", raw_body, hashlib.sha256).hexdigest()

    assert RazorpayProvider.verify_checkout_signature(
        "order_1", "pay_1", checkout_signature, "test-secret"
    )
    assert not RazorpayProvider.verify_checkout_signature(
        "wrong_order", "pay_1", checkout_signature, "test-secret"
    )
    assert RazorpayProvider.verify_webhook_signature(raw_body, webhook_signature, "webhook-secret")
    assert not RazorpayProvider.verify_webhook_signature(
        raw_body + b" ", webhook_signature, "webhook-secret"
    )


def test_money_conversion_is_exact_and_rejects_unsupported_or_overprecise_values():
    assert amount_to_minor(Decimal("100.00"), "INR") == 10000
    assert amount_to_minor(Decimal("295"), "JPY") == 295
    with pytest.raises(AppError, match="Currency"):
        amount_to_minor(Decimal("1.00"), "XYZ")
    with pytest.raises(AppError, match="precision"):
        amount_to_minor(Decimal("1.001"), "INR")


def test_test_mode_rejects_live_razorpay_keys():
    with pytest.raises(ValueError, match="Test mode"):
        Settings(
            _env_file=None,
            payment_provider="razorpay",
            razorpay_key_id="rzp_live_wrong_mode",
            razorpay_key_secret="secret",
            razorpay_webhook_secret="webhook",
        )

    with pytest.raises(ProviderConfigurationError):
        RazorpayProvider(
            httpx.AsyncClient(),
            base_url="https://api.razorpay.com/v1",
            key_id="rzp_live_wrong_mode",
            key_secret="secret",
            webhook_secret="webhook",
        )
