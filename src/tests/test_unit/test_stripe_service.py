import hashlib
import hmac
import json
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import stripe

from payments import (
    CheckoutLineItem,
    PaymentProviderError,
    PaymentsNotConfiguredError,
    StripePaymentService,
    WebhookVerificationError
)
from payments.stripe_service import to_minor_units

WEBHOOK_SECRET = "whsec_test_secret"


def make_service(secret_key: str = "sk_test_123", webhook_secret: str = WEBHOOK_SECRET) -> StripePaymentService:
    return StripePaymentService(
        secret_key=secret_key,
        webhook_secret=webhook_secret,
        currency="usd",
        success_url="http://127.0.0.1/payments/success/",
        cancel_url="http://127.0.0.1/payments/cancel/",
    )


def sign(payload: str, secret: str = WEBHOOK_SECRET, timestamp: int | None = None) -> str:
    """
    Build a Stripe-Signature header the same way Stripe does: HMAC-SHA256 of "<timestamp>.<payload>".
    """
    timestamp = timestamp or int(time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.{payload}".encode(), hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


@pytest.mark.parametrize(
    "amount, cents",
    [(Decimal("9.99"), 999), (Decimal("0.01"), 1), (Decimal("10"), 1000), (Decimal("0.005"), 1)],
)
def test_to_minor_units(amount, cents):
    assert to_minor_units(amount) == cents


def test_valid_signature_returns_event():
    payload = json.dumps({"type": "checkout.session.completed", "data": {"object": {"id": "cs_1"}}})

    event = make_service().parse_webhook_event(payload.encode(), sign(payload))

    assert event["type"] == "checkout.session.completed"
    assert event["data"]["object"]["id"] == "cs_1"


@pytest.mark.parametrize(
    "header",
    [
        "t=1,v1=deadbeef",
        "",
        "garbage",
    ],
)
def test_invalid_signatures_are_rejected(header):
    with pytest.raises(WebhookVerificationError):
        make_service().parse_webhook_event(b'{"type": "x"}', header)


def test_signature_with_another_secret_is_rejected():
    payload = '{"type": "x"}'

    with pytest.raises(WebhookVerificationError):
        make_service().parse_webhook_event(payload.encode(), sign(payload, secret="whsec_other"))


def test_old_signature_is_rejected():
    payload = '{"type": "x"}'
    old = int(time.time()) - 3600

    with pytest.raises(WebhookVerificationError):
        make_service().parse_webhook_event(payload.encode(), sign(payload, timestamp=old))


def test_webhook_without_secret_is_not_configured():
    with pytest.raises(PaymentsNotConfiguredError):
        make_service(webhook_secret="").parse_webhook_event(b"{}", "t=1,v1=x")


@pytest.mark.asyncio
async def test_checkout_without_key_is_not_configured():
    with pytest.raises(PaymentsNotConfiguredError):
        await make_service(secret_key="").create_checkout_session(1, [], "a@b.com")


@pytest.mark.asyncio
async def test_checkout_session_parameters():
    fake_session = SimpleNamespace(id="cs_test_42", url="https://checkout.stripe.com/c/pay/cs_test_42")
    items = [CheckoutLineItem(name="Movie A", amount=Decimal("9.99")), CheckoutLineItem("Movie B", Decimal("5"))]

    with patch.object(stripe.checkout.Session, "create", return_value=fake_session) as create:
        session = await make_service().create_checkout_session(42, items, "buyer@example.com")

    assert (session.id, session.url) == ("cs_test_42", "https://checkout.stripe.com/c/pay/cs_test_42")
    kwargs = create.call_args.kwargs
    assert kwargs["api_key"] == "sk_test_123"
    assert kwargs["mode"] == "payment"
    assert kwargs["metadata"] == {"order_id": "42"}
    assert kwargs["customer_email"] == "buyer@example.com"
    assert kwargs["success_url"] == "http://127.0.0.1/payments/success/?session_id={CHECKOUT_SESSION_ID}"
    assert [item["price_data"]["unit_amount"] for item in kwargs["line_items"]] == [999, 500]
    assert kwargs["line_items"][0]["price_data"]["product_data"] == {"name": "Movie A"}


@pytest.mark.asyncio
async def test_stripe_errors_become_provider_errors():
    with patch.object(stripe.checkout.Session, "create", side_effect=stripe.InvalidRequestError("bad", None)):
        with pytest.raises(PaymentProviderError):
            await make_service().create_checkout_session(1, [CheckoutLineItem("A", Decimal("1"))], "a@b.com")
