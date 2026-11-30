"""
Payments: the Stripe webhook that confirms payments, and the user's payment history.
"""
import logging
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config import get_payment_service
from database import (
    OrderModel,
    OrderStatusEnum,
    PaymentModel,
    PaymentStatusEnum,
    UserModel,
    get_db
)
from payments import PaymentServiceInterface, PaymentsNotConfiguredError, WebhookVerificationError
from schemas.purchases import PaymentSchema, WebhookResponseSchema
from security.dependencies import get_current_user

logger = logging.getLogger(__name__)

router = APIRouter()


async def handle_checkout_completed(db: AsyncSession, session: dict) -> bool:
    """
    Mark the order as paid and save the payment. Returns False when there is nothing to change.

    Stripe may send the same event more than once, so a paid order is never paid twice.
    """
    if session.get("payment_status") != "paid":
        return False
    try:
        order_id = int(session["metadata"]["order_id"])
    except (KeyError, TypeError, ValueError):
        logger.warning("Checkout session %s has no order_id in metadata", session.get("id"))
        return False

    order = await db.get(OrderModel, order_id)
    if order is None or order.status != OrderStatusEnum.PENDING:
        return False

    amount = Decimal(session.get("amount_total", 0)) / 100
    if amount != order.total_amount:
        logger.warning("Order %s: paid %s, expected %s", order.id, amount, order.total_amount)
        return False

    order.status = OrderStatusEnum.PAID
    db.add(
        PaymentModel(
            user_id=order.user_id,
            order_id=order.id,
            status=PaymentStatusEnum.SUCCESSFUL,
            amount=amount,
            external_payment_id=session.get("payment_intent") or session["id"],
        )
    )
    await db.commit()
    return True


@router.post(
    "/webhook/",
    response_model=WebhookResponseSchema,
    summary="Stripe webhook (called by Stripe, not by users)",
    description=(
        "Stripe sends events here with a `Stripe-Signature` header. The signature is checked with "
        "`STRIPE_WEBHOOK_SECRET`; `checkout.session.completed` marks the order `paid` and records a payment. "
        "Locally: `stripe listen --forward-to localhost:8000/api/v1/payments/webhook/`."
    ),
    responses={
        400: {"description": "Invalid payload or signature."},
        503: {"description": "The webhook secret is not configured."},
    },
)
async def stripe_webhook(
        request: Request,
        stripe_signature: str = Header("", alias="Stripe-Signature"),
        db: AsyncSession = Depends(get_db),
        payment_service: PaymentServiceInterface = Depends(get_payment_service),
) -> WebhookResponseSchema:
    payload = await request.body()
    try:
        event = payment_service.parse_webhook_event(payload, stripe_signature)
    except PaymentsNotConfiguredError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Payments are not configured.")
    except WebhookVerificationError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid webhook signature or payload.")

    event_type = event.get("type", "")
    handled = False
    if event_type == "checkout.session.completed":
        handled = await handle_checkout_completed(db, event["data"]["object"])
    return WebhookResponseSchema(event_type=event_type, handled=handled)


@router.get(
    "/",
    response_model=list[PaymentSchema],
    summary="My payment history",
    responses={401: {"description": "Missing, invalid or expired access token."}},
)
async def list_my_payments(
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> list[PaymentSchema]:
    payments = (
        await db.execute(
            select(PaymentModel).where(PaymentModel.user_id == user.id).order_by(PaymentModel.id.desc())
        )
    ).scalars().all()
    return [PaymentSchema.model_validate(payment) for payment in payments]
