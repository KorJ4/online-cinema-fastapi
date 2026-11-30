from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from database.models.purchases import OrderStatusEnum, PaymentStatusEnum


class CartItemAddSchema(BaseModel):
    movie_id: int = Field(..., ge=1)

    model_config = {"json_schema_extra": {"examples": [{"movie_id": 1}]}}


class CartItemSchema(BaseModel):
    movie_id: int
    name: str
    price: Decimal
    added_at: datetime


class CartSchema(BaseModel):
    id: int
    user_id: int
    items: list[CartItemSchema]
    total_items: int
    total_price: Decimal = Field(..., description='Sum of current movie prices, as a string, e.g. `"19.98"`.')


class OrderItemSchema(BaseModel):
    movie_id: int
    name: str
    price_at_order: Decimal


class OrderSchema(BaseModel):
    id: int
    user_id: int
    status: OrderStatusEnum
    total_amount: Decimal
    created_at: datetime
    items: list[OrderItemSchema]


class OrderCreatedSchema(OrderSchema):
    skipped_movie_ids: list[int] = Field(
        default_factory=list,
        description="Movies left out: already purchased or waiting in another pending order.",
    )


class CheckoutResponseSchema(BaseModel):
    order_id: int
    session_id: str
    checkout_url: str = Field(..., description="Open this Stripe page to pay.")


class PaymentSchema(BaseModel):
    id: int
    order_id: int
    status: PaymentStatusEnum
    amount: Decimal
    external_payment_id: str
    created_at: datetime

    model_config = {"from_attributes": True}


class WebhookResponseSchema(BaseModel):
    received: bool = True
    event_type: str
    handled: bool = Field(..., description="`true` when the event changed an order.")
