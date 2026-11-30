"""
Orders: turn the cart into an order, pay it with Stripe Checkout, cancel it, see history.
"""
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Select, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from config import get_payment_service
from database import (
    CartItemModel,
    MovieModel,
    OrderItemModel,
    OrderModel,
    OrderStatusEnum,
    UserGroupEnum,
    UserModel,
    get_db
)
from payments import (
    CheckoutLineItem,
    PaymentProviderError,
    PaymentServiceInterface,
    PaymentsNotConfiguredError
)
from routes.cart import get_or_create_cart
from routes.movie_filters import MovieFilters, apply_movie_filters, get_movie_filters
from routes.movies import paginate_movies
from schemas import MovieListResponseSchema
from schemas.purchases import CheckoutResponseSchema, OrderCreatedSchema, OrderItemSchema, OrderSchema
from security.dependencies import get_current_user, require_admin

router = APIRouter()

UNAUTHORIZED = {401: {"description": "Missing, invalid or expired access token."}}
ORDER_NOT_FOUND = {404: {"description": "Order not found (or it is not yours)."}}


def orders_query() -> Select:
    return select(OrderModel).options(selectinload(OrderModel.items).selectinload(OrderItemModel.movie))


def to_schema(order: OrderModel) -> OrderSchema:
    return OrderSchema(
        id=order.id,
        user_id=order.user_id,
        status=order.status,
        total_amount=order.total_amount,
        created_at=order.created_at,
        items=[
            OrderItemSchema(movie_id=item.movie_id, name=item.movie.name, price_at_order=item.price_at_order)
            for item in order.items
        ],
    )


async def movie_ids_in_orders(db: AsyncSession, user_id: int, order_status: OrderStatusEnum) -> set[int]:
    stmt = (
        select(OrderItemModel.movie_id)
        .join(OrderModel, OrderModel.id == OrderItemModel.order_id)
        .where(OrderModel.user_id == user_id, OrderModel.status == order_status)
    )
    return set((await db.execute(stmt)).scalars().all())


async def load_order(db: AsyncSession, order_id: int, user: UserModel) -> OrderModel:
    """
    The owner can open their order; admins can open any order.
    """
    order = await db.scalar(
        orders_query().where(OrderModel.id == order_id).execution_options(populate_existing=True)
    )
    if order is None or (order.user_id != user.id and user.group.name != UserGroupEnum.ADMIN):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    return order


@router.post(
    "/",
    response_model=OrderCreatedSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Place an order from my cart",
    description=(
        "Moves every movie from the cart into a new `pending` order and fixes its current price. "
        "Movies you already bought or that wait in another pending order are skipped "
        "(see `skipped_movie_ids`) and removed from the cart. Pay with `POST /orders/{id}/checkout/`."
    ),
    responses={
        **UNAUTHORIZED,
        400: {"description": "The cart is empty."},
        409: {"description": "Every movie in the cart is already bought or waits in another order."},
    },
)
async def create_order(
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> OrderCreatedSchema:
    cart = await get_or_create_cart(db, user.id)
    if not cart.items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Your cart is empty.")

    unavailable = (
        await movie_ids_in_orders(db, user.id, OrderStatusEnum.PAID)
        | await movie_ids_in_orders(db, user.id, OrderStatusEnum.PENDING)
    )
    to_order = [item for item in cart.items if item.movie_id not in unavailable]
    skipped = [item.movie_id for item in cart.items if item.movie_id in unavailable]

    if not to_order:
        await db.execute(delete(CartItemModel).where(CartItemModel.cart_id == cart.id))
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="All movies in the cart are already purchased or waiting in another order.",
        )

    order = OrderModel(
        user_id=user.id,
        status=OrderStatusEnum.PENDING,
        total_amount=sum((item.movie.price for item in to_order), Decimal("0.00")),
        items=[OrderItemModel(movie_id=item.movie_id, price_at_order=item.movie.price) for item in to_order],
    )
    db.add(order)
    await db.execute(delete(CartItemModel).where(CartItemModel.cart_id == cart.id))
    await db.commit()

    created = await load_order(db, order.id, user)
    return OrderCreatedSchema(**to_schema(created).model_dump(), skipped_movie_ids=skipped)


@router.get(
    "/",
    response_model=list[OrderSchema],
    summary="My orders",
    description="All my orders, newest first, with movies, prices at the moment of ordering and status.",
    responses=UNAUTHORIZED,
)
async def list_my_orders(
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> list[OrderSchema]:
    orders = (
        await db.execute(
            orders_query().where(OrderModel.user_id == user.id).order_by(OrderModel.id.desc())
        )
    ).scalars().all()
    return [to_schema(order) for order in orders]


@router.get(
    "/admin/",
    response_model=list[OrderSchema],
    summary="All orders with filters (admin)",
    responses={**UNAUTHORIZED, 403: {"description": "Only admins can see all orders."}},
)
async def list_all_orders(
        user_id: Optional[int] = Query(None, description="Only orders of this user."),
        order_status: Optional[OrderStatusEnum] = Query(None, alias="status", description="Only this status."),
        date_from: Optional[date] = Query(None, description="Created on this day or later (UTC)."),
        date_to: Optional[date] = Query(None, description="Created on this day or earlier (UTC)."),
        db: AsyncSession = Depends(get_db),
        _admin: UserModel = Depends(require_admin),
) -> list[OrderSchema]:
    stmt = orders_query()
    if user_id is not None:
        stmt = stmt.where(OrderModel.user_id == user_id)
    if order_status is not None:
        stmt = stmt.where(OrderModel.status == order_status)
    if date_from is not None:
        stmt = stmt.where(OrderModel.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to is not None:
        stmt = stmt.where(OrderModel.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    orders = (await db.execute(stmt.order_by(OrderModel.id.desc()))).scalars().all()
    return [to_schema(order) for order in orders]


@router.get(
    "/purchased-movies/",
    response_model=MovieListResponseSchema,
    summary="Movies I have bought",
    description="Movies from my paid orders with the same search, filters and sorting as the catalog.",
    responses=UNAUTHORIZED,
)
async def list_purchased_movies(
        page: int = Query(1, ge=1, description="Page number (1-based index)"),
        per_page: int = Query(10, ge=1, le=20, description="Number of items per page"),
        filters: MovieFilters = Depends(get_movie_filters),
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> MovieListResponseSchema:
    purchased = (
        select(OrderItemModel.movie_id)
        .join(OrderModel, OrderModel.id == OrderItemModel.order_id)
        .where(OrderModel.user_id == user.id, OrderModel.status == OrderStatusEnum.PAID)
    )
    stmt = select(MovieModel).where(MovieModel.id.in_(purchased))
    return await paginate_movies(
        db=db,
        stmt=apply_movie_filters(stmt, filters),
        filters=filters,
        page=page,
        per_page=per_page,
        base_path="/orders/purchased-movies/",
        empty_ok=True,
    )


@router.get(
    "/{order_id}/",
    response_model=OrderSchema,
    summary="One order",
    responses={**UNAUTHORIZED, **ORDER_NOT_FOUND},
)
async def get_order(
        order_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> OrderSchema:
    return to_schema(await load_order(db, order_id, user))


@router.post(
    "/{order_id}/cancel/",
    response_model=OrderSchema,
    summary="Cancel an unpaid order",
    description="Only `pending` orders can be canceled. Paid orders need a refund through support.",
    responses={**UNAUTHORIZED, **ORDER_NOT_FOUND, 409: {"description": "The order is not pending."}},
)
async def cancel_order(
        order_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> OrderSchema:
    order = await load_order(db, order_id, user)
    if order.status != OrderStatusEnum.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only pending orders can be canceled; this one is {order.status.value}.",
        )
    order.status = OrderStatusEnum.CANCELED
    await db.commit()
    return to_schema(await load_order(db, order_id, user))


@router.post(
    "/{order_id}/checkout/",
    response_model=CheckoutResponseSchema,
    summary="Pay for an order with Stripe",
    description=(
        "Creates a Stripe Checkout session and returns `checkout_url`. Open it, pay (in test mode use "
        "card `4242 4242 4242 4242`), and Stripe calls `POST /payments/webhook/`, which marks the order `paid`."
    ),
    responses={
        **UNAUTHORIZED,
        **ORDER_NOT_FOUND,
        409: {"description": "The order is not pending."},
        502: {"description": "Stripe rejected the request."},
        503: {"description": "Stripe keys are not configured on the server."},
    },
)
async def checkout_order(
        order_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
        payment_service: PaymentServiceInterface = Depends(get_payment_service),
) -> CheckoutResponseSchema:
    order = await load_order(db, order_id, user)
    if order.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    if order.status != OrderStatusEnum.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only pending orders can be paid; this one is {order.status.value}.",
        )

    try:
        session = await payment_service.create_checkout_session(
            order_id=order.id,
            items=[CheckoutLineItem(name=item.movie.name, amount=item.price_at_order) for item in order.items],
            customer_email=user.email,
        )
    except PaymentsNotConfiguredError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Payments are not configured.")
    except PaymentProviderError as error:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Payment provider error: {error}")

    order.stripe_session_id = session.id
    await db.commit()
    return CheckoutResponseSchema(order_id=order.id, session_id=session.id, checkout_url=session.url)
