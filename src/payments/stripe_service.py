import asyncio
import json
from decimal import ROUND_HALF_UP, Decimal

import stripe

from payments.interfaces import (
    CheckoutLineItem,
    CheckoutSession,
    PaymentProviderError,
    PaymentServiceInterface,
    PaymentsNotConfiguredError,
    WebhookVerificationError
)


def to_minor_units(amount: Decimal) -> int:
    """
    Stripe counts money in the smallest unit: 9.99 USD -> 999 cents.
    """
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class StripePaymentService(PaymentServiceInterface):
    """
    Stripe Checkout: the user pays on a page hosted by Stripe, and Stripe reports the result
    to `POST /api/v1/payments/webhook/`. Card data never touches this API.
    """

    def __init__(
            self,
            secret_key: str,
            webhook_secret: str,
            currency: str,
            success_url: str,
            cancel_url: str,
    ) -> None:
        self._secret_key = secret_key
        self._webhook_secret = webhook_secret
        self._currency = currency
        self._success_url = success_url
        self._cancel_url = cancel_url

    async def create_checkout_session(
            self,
            order_id: int,
            items: list[CheckoutLineItem],
            customer_email: str,
    ) -> CheckoutSession:
        if not self._secret_key:
            raise PaymentsNotConfiguredError("STRIPE_SECRET_KEY is not set.")

        line_items = [
            {
                "price_data": {
                    "currency": self._currency,
                    "product_data": {"name": item.name},
                    "unit_amount": to_minor_units(item.amount),
                },
                "quantity": 1,
            }
            for item in items
        ]
        try:
            # The Stripe SDK is synchronous; a worker thread keeps the event loop free.
            session = await asyncio.to_thread(
                stripe.checkout.Session.create,
                api_key=self._secret_key,
                mode="payment",
                line_items=line_items,
                customer_email=customer_email,
                client_reference_id=str(order_id),
                metadata={"order_id": str(order_id)},
                success_url=f"{self._success_url}?session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=self._cancel_url,
            )
        except stripe.StripeError as error:
            raise PaymentProviderError(str(error)) from error
        return CheckoutSession(id=session.id, url=session.url)

    def parse_webhook_event(self, payload: bytes, signature: str) -> dict:
        if not self._webhook_secret:
            raise PaymentsNotConfiguredError("STRIPE_WEBHOOK_SECRET is not set.")
        try:
            body = payload.decode("utf-8")
            # Without tolerance the SDK does not check the timestamp, and an old intercepted webhook
            # could be replayed. Stripe's own construct_event uses 300 seconds.
            stripe.WebhookSignature.verify_header(
                body, signature, self._webhook_secret, tolerance=stripe.Webhook.DEFAULT_TOLERANCE
            )
            return json.loads(body)
        except (UnicodeDecodeError, ValueError, stripe.SignatureVerificationError) as error:
            raise WebhookVerificationError(str(error)) from error
