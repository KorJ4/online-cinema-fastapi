import json

from payments import (
    CheckoutLineItem,
    CheckoutSession,
    PaymentServiceInterface,
    WebhookVerificationError
)


class FakePaymentService(PaymentServiceInterface):
    """
    In-memory stand-in for Stripe: remembers created sessions and accepts webhooks
    whose signature equals ``VALID_SIGNATURE``.
    """

    VALID_SIGNATURE = "valid-test-signature"

    def __init__(self) -> None:
        self.sessions: list[dict] = []
        self.error: Exception | None = None

    async def create_checkout_session(
            self,
            order_id: int,
            items: list[CheckoutLineItem],
            customer_email: str,
    ) -> CheckoutSession:
        if self.error is not None:
            raise self.error
        session_id = f"cs_test_{order_id}_{len(self.sessions) + 1}"
        self.sessions.append(
            {"id": session_id, "order_id": order_id, "items": items, "customer_email": customer_email}
        )
        return CheckoutSession(id=session_id, url=f"https://checkout.stripe.test/pay/{session_id}")

    def parse_webhook_event(self, payload: bytes, signature: str) -> dict:
        if signature != self.VALID_SIGNATURE:
            raise WebhookVerificationError("Bad signature.")
        try:
            return json.loads(payload)
        except ValueError as error:
            raise WebhookVerificationError(str(error)) from error
