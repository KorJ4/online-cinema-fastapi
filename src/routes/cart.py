"""
Shopping cart: every user has one cart with at most one copy of each movie.
"""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database import CartItemModel, CartModel, OrderItemModel, OrderModel, OrderStatusEnum, UserModel, get_db
from routes.engagement import get_movie_or_404
from schemas.purchases import CartItemAddSchema, CartItemSchema, CartSchema
from security.dependencies import get_current_user, require_admin

router = APIRouter()

UNAUTHORIZED = {401: {"description": "Missing, invalid or expired access token."}}


async def get_or_create_cart(db: AsyncSession, user_id: int) -> CartModel:
    """
    Return the user's cart with items and movies loaded; create an empty cart on first use.
    """
    stmt = (
        select(CartModel)
        .options(selectinload(CartModel.items).selectinload(CartItemModel.movie))
        .where(CartModel.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    cart = await db.scalar(stmt)
    if cart is None:
        cart = CartModel(user_id=user_id, items=[])
        db.add(cart)
        await db.commit()
        cart = await db.scalar(stmt)
    return cart


def to_schema(cart: CartModel) -> CartSchema:
    items = [
        CartItemSchema(movie_id=item.movie_id, name=item.movie.name, price=item.movie.price, added_at=item.added_at)
        for item in cart.items
    ]
    return CartSchema(
        id=cart.id,
        user_id=cart.user_id,
        items=items,
        total_items=len(items),
        total_price=sum((item.price for item in items), Decimal("0.00")),
    )


@router.get(
    "/",
    response_model=CartSchema,
    summary="My cart",
    description="Movies in the cart with their current prices and the total. An empty cart is created on first use.",
    responses=UNAUTHORIZED,
)
async def get_cart(
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> CartSchema:
    return to_schema(await get_or_create_cart(db, user.id))


@router.post(
    "/items/",
    response_model=CartSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Add a movie to my cart",
    responses={
        **UNAUTHORIZED,
        404: {"description": "Movie with the given ID was not found."},
        409: {"description": "The movie is already in the cart or already purchased."},
    },
)
async def add_to_cart(
        data: CartItemAddSchema,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> CartSchema:
    await get_movie_or_404(db, data.movie_id)
    already_bought = await db.scalar(
        select(OrderItemModel.id)
        .join(OrderModel, OrderModel.id == OrderItemModel.order_id)
        .where(
            OrderModel.user_id == user.id,
            OrderModel.status == OrderStatusEnum.PAID,
            OrderItemModel.movie_id == data.movie_id,
        )
        .limit(1)
    )
    if already_bought:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You have already purchased this movie.")
    cart = await get_or_create_cart(db, user.id)
    db.add(CartItemModel(cart_id=cart.id, movie_id=data.movie_id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The movie is already in the cart.")
    return to_schema(await get_or_create_cart(db, user.id))


@router.delete(
    "/items/{movie_id}/",
    response_model=CartSchema,
    summary="Remove a movie from my cart",
    responses={**UNAUTHORIZED, 404: {"description": "The movie is not in the cart."}},
)
async def remove_from_cart(
        movie_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> CartSchema:
    cart = await get_or_create_cart(db, user.id)
    result = await db.execute(
        delete(CartItemModel).where(CartItemModel.cart_id == cart.id, CartItemModel.movie_id == movie_id)
    )
    if not result.rowcount:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The movie is not in the cart.")
    await db.commit()
    return to_schema(await get_or_create_cart(db, user.id))


@router.delete(
    "/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Empty my cart",
    responses=UNAUTHORIZED,
)
async def clear_cart(
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> Response:
    cart = await get_or_create_cart(db, user.id)
    await db.execute(delete(CartItemModel).where(CartItemModel.cart_id == cart.id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/users/{user_id}/",
    response_model=CartSchema,
    summary="Cart of any user (admin)",
    description="Admins can look into users' carts, e.g. to help with a purchase problem.",
    responses={**UNAUTHORIZED, 403: {"description": "Only admins can see other carts."}},
)
async def get_user_cart(
        user_id: int,
        db: AsyncSession = Depends(get_db),
        _admin: UserModel = Depends(require_admin),
) -> CartSchema:
    if await db.get(UserModel, user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    return to_schema(await get_or_create_cart(db, user_id))
