from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class CheckoutLineItem:
    name: str
    amount: Decimal


@dataclass(frozen=True)
class CheckoutSession:
    id: str
    url: str


class PaymentsNotConfiguredError(Exception):
    """The provider keys are missing, so payments cannot be started."""


class PaymentProviderError(Exception):
    """The payment provider rejected the request or could not be reached."""


class WebhookVerificationError(Exception):
    """The webhook body or its signature is not valid."""


class PaymentServiceInterface(ABC):
    """
    What the API needs from a payment provider. Routes depend on this interface,
    so tests can swap Stripe for a fake without network calls.
    """

    @abstractmethod
    async def create_checkout_session(
            self,
            order_id: int,
            items: list[CheckoutLineItem],
            customer_email: str,
    ) -> CheckoutSession:
        """
        Create a hosted payment page for the order and return its ID and URL.
        """

    @abstractmethod
    def parse_webhook_event(self, payload: bytes, signature: str) -> dict:
        """
        Check the webhook signature and return the event as a dict.

        Raises:
            WebhookVerificationError: the signature or the JSON is invalid.
        """
