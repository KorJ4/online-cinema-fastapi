from decimal import Decimal

import pytest
from sqlalchemy import select

from database import CartItemModel, MovieModel, UserGroupEnum

CART_URL = "/api/v1/cart/"
ITEMS_URL = "/api/v1/cart/items/"


async def movies(db_session, count: int = 3) -> list[MovieModel]:
    stmt = select(MovieModel).order_by(MovieModel.id).limit(count)
    return list((await db_session.execute(stmt)).scalars())


@pytest.fixture
async def buyer(user_factory, auth_headers):
    user = await user_factory(email="buyer@example.com")
    return user, auth_headers(user)


@pytest.mark.asyncio
async def test_new_user_gets_an_empty_cart(client, buyer):
    user, headers = buyer

    response = await client.get(CART_URL, headers=headers)

    assert response.status_code == 200
    data = response.json()
    assert data["user_id"] == user.id
    assert (data["items"], data["total_items"], data["total_price"]) == ([], 0, "0.00")


@pytest.mark.asyncio
async def test_add_movies_and_total(client, db_session, seed_database, buyer):
    _, headers = buyer
    first, second, _ = await movies(db_session)
    second.price = Decimal("4.50")
    await db_session.commit()

    await client.post(ITEMS_URL, json={"movie_id": first.id}, headers=headers)
    response = await client.post(ITEMS_URL, json={"movie_id": second.id}, headers=headers)

    assert response.status_code == 201
    data = response.json()
    assert [item["movie_id"] for item in data["items"]] == [first.id, second.id]
    assert data["items"][0]["name"] == first.name
    assert data["items"][0]["price"] == "9.99"
    assert data["total_items"] == 2
    assert data["total_price"] == "14.49"


@pytest.mark.asyncio
async def test_same_movie_only_once(client, db_session, seed_database, buyer):
    _, headers = buyer
    movie = (await movies(db_session, 1))[0]
    await client.post(ITEMS_URL, json={"movie_id": movie.id}, headers=headers)

    duplicate = await client.post(ITEMS_URL, json={"movie_id": movie.id}, headers=headers)

    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "The movie is already in the cart."
    assert len((await db_session.execute(select(CartItemModel))).scalars().all()) == 1


@pytest.mark.asyncio
async def test_remove_one_movie_and_clear(client, db_session, seed_database, buyer):
    _, headers = buyer
    first, second, third = await movies(db_session)
    for movie in (first, second, third):
        await client.post(ITEMS_URL, json={"movie_id": movie.id}, headers=headers)

    removed = await client.delete(f"{ITEMS_URL}{second.id}/", headers=headers)
    assert removed.status_code == 200
    assert [item["movie_id"] for item in removed.json()["items"]] == [first.id, third.id]
    missing = await client.delete(f"{ITEMS_URL}{second.id}/", headers=headers)
    assert missing.status_code == 404

    cleared = await client.delete(CART_URL, headers=headers)
    assert cleared.status_code == 204
    assert (await client.get(CART_URL, headers=headers)).json()["total_items"] == 0


@pytest.mark.asyncio
async def test_carts_are_separate(client, db_session, seed_database, buyer, user_factory, auth_headers):
    _, headers = buyer
    other = auth_headers(await user_factory(email="other@example.com"))
    movie = (await movies(db_session, 1))[0]

    await client.post(ITEMS_URL, json={"movie_id": movie.id}, headers=headers)
    response = await client.post(ITEMS_URL, json={"movie_id": movie.id}, headers=other)

    assert response.status_code == 201
    assert (await client.get(CART_URL, headers=headers)).json()["total_items"] == 1


@pytest.mark.asyncio
async def test_price_change_is_visible_in_cart(client, db_session, seed_database, buyer):
    _, headers = buyer
    movie = (await movies(db_session, 1))[0]
    await client.post(ITEMS_URL, json={"movie_id": movie.id}, headers=headers)
    movie.price = Decimal("1.00")
    await db_session.commit()

    response = await client.get(CART_URL, headers=headers)

    assert response.json()["total_price"] == "1.00"


@pytest.mark.asyncio
async def test_cart_validation_and_auth(client, buyer):
    _, headers = buyer

    assert (await client.get(CART_URL)).status_code == 401
    assert (await client.post(ITEMS_URL, json={"movie_id": 1})).status_code == 401
    assert (await client.post(ITEMS_URL, json={"movie_id": 999}, headers=headers)).status_code == 404
    assert (await client.post(ITEMS_URL, json={"movie_id": 0}, headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_admin_can_see_user_cart(client, db_session, seed_database, buyer, user_factory, auth_headers):
    user, headers = buyer
    admin = auth_headers(await user_factory(email="admin@example.com", group=UserGroupEnum.ADMIN))
    moderator = auth_headers(await user_factory(email="mod@example.com", group=UserGroupEnum.MODERATOR))
    movie = (await movies(db_session, 1))[0]
    await client.post(ITEMS_URL, json={"movie_id": movie.id}, headers=headers)

    as_admin = await client.get(f"{CART_URL}users/{user.id}/", headers=admin)
    as_moderator = await client.get(f"{CART_URL}users/{user.id}/", headers=moderator)
    unknown = await client.get(f"{CART_URL}users/999/", headers=admin)

    assert as_admin.status_code == 200
    assert [item["movie_id"] for item in as_admin.json()["items"]] == [movie.id]
    assert as_moderator.status_code == 403
    assert unknown.status_code == 404


@pytest.mark.asyncio
async def test_movie_detail_shows_price_and_moderator_can_change_it(
        client, db_session, seed_database, moderator_headers
):
    movie = (await movies(db_session, 1))[0]

    before = await client.get(f"/api/v1/theater/movies/{movie.id}/")
    await client.patch(f"/api/v1/theater/movies/{movie.id}/", json={"price": "12.50"}, headers=moderator_headers)
    after = await client.get(f"/api/v1/theater/movies/{movie.id}/")

    assert before.json()["price"] == "9.99"
    assert after.json()["price"] == "12.50"
