from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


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
