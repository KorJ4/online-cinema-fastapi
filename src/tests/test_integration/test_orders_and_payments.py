import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from database import MovieModel, OrderModel, PaymentModel, UserGroupEnum
from payments import PaymentProviderError, PaymentsNotConfiguredError
from tests.doubles.fakes.payments import FakePaymentService

ORDERS_URL = "/api/v1/orders/"
CART_ITEMS_URL = "/api/v1/cart/items/"
WEBHOOK_URL = "/api/v1/payments/webhook/"
PAYMENTS_URL = "/api/v1/payments/"


async def movies(db_session, count: int = 3) -> list[MovieModel]:
    stmt = select(MovieModel).order_by(MovieModel.id).limit(count)
    return list((await db_session.execute(stmt)).scalars())


@pytest.fixture
async def buyer(user_factory, auth_headers):
    user = await user_factory(email="buyer@example.com")
    return user, auth_headers(user)


async def fill_cart(client, headers: dict, movie_ids: list[int]) -> None:
    for movie_id in movie_ids:
        response = await client.post(CART_ITEMS_URL, json={"movie_id": movie_id}, headers=headers)
        assert response.status_code == 201, response.text


def completed_event(order_id: int, amount_cents: int, session_id: str = "cs_test_1", paid: bool = True) -> bytes:
    return json.dumps({
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "payment_intent": f"pi_{session_id}",
                "payment_status": "paid" if paid else "unpaid",
                "amount_total": amount_cents,
                "metadata": {"order_id": str(order_id)},
            }
        },
    }).encode()


async def send_webhook(client, body: bytes, signature: str = FakePaymentService.VALID_SIGNATURE):
    return await client.post(
        WEBHOOK_URL, content=body, headers={"Stripe-Signature": signature, "Content-Type": "application/json"}
    )


async def place_order(client, db_session, headers: dict, count: int = 2) -> dict:
    picked = await movies(db_session, count)
    await fill_cart(client, headers, [movie.id for movie in picked])
    response = await client.post(ORDERS_URL, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_order_is_created_from_cart_and_cart_is_emptied(client, db_session, seed_database, buyer):
    user, headers = buyer
    first, second, _ = await movies(db_session)
    second.price = Decimal("5.01")
    await db_session.commit()
    await fill_cart(client, headers, [first.id, second.id])

    response = await client.post(ORDERS_URL, headers=headers)

    assert response.status_code == 201
    order = response.json()
    assert order["user_id"] == user.id
    assert order["status"] == "pending"
    assert order["total_amount"] == "15.00"
    assert [(i["movie_id"], i["price_at_order"]) for i in order["items"]] == [(first.id, "9.99"), (second.id, "5.01")]
    assert order["skipped_movie_ids"] == []
    assert (await client.get("/api/v1/cart/", headers=headers)).json()["total_items"] == 0


@pytest.mark.asyncio
async def test_price_is_fixed_at_order_time(client, db_session, seed_database, buyer):
    _, headers = buyer
    order = await place_order(client, db_session, headers, count=1)
    movie = (await movies(db_session, 1))[0]
    movie.price = Decimal("99.00")
    await db_session.commit()

    response = await client.get(f"{ORDERS_URL}{order['id']}/", headers=headers)

    assert response.json()["items"][0]["price_at_order"] == "9.99"
    assert response.json()["total_amount"] == "9.99"


@pytest.mark.asyncio
async def test_empty_cart_cannot_be_ordered(client, buyer):
    _, headers = buyer

    response = await client.post(ORDERS_URL, headers=headers)

    assert response.status_code == 400
    assert response.json()["detail"] == "Your cart is empty."


@pytest.mark.asyncio
async def test_movies_in_pending_order_are_skipped(client, db_session, seed_database, buyer):
    _, headers = buyer
    first, second, third = await movies(db_session)
    await fill_cart(client, headers, [first.id])
    await client.post(ORDERS_URL, headers=headers)

    await fill_cart(client, headers, [first.id, third.id])
    response = await client.post(ORDERS_URL, headers=headers)

    assert response.status_code == 201
    assert [item["movie_id"] for item in response.json()["items"]] == [third.id]
    assert response.json()["skipped_movie_ids"] == [first.id]

    await fill_cart(client, headers, [first.id])
    nothing_left = await client.post(ORDERS_URL, headers=headers)
    assert nothing_left.status_code == 409
    assert second.id != first.id


@pytest.mark.asyncio
async def test_checkout_returns_stripe_url(client, db_session, seed_database, buyer, payment_service_fake):
    user, headers = buyer
    order = await place_order(client, db_session, headers)

    response = await client.post(f"{ORDERS_URL}{order['id']}/checkout/", headers=headers)

    assert response.status_code == 200
    data = response.json()
    session = payment_service_fake.sessions[0]
    assert data == {
        "order_id": order["id"],
        "session_id": session["id"],
        "checkout_url": f"https://checkout.stripe.test/pay/{session['id']}",
    }
    assert session["customer_email"] == user.email
    assert [item.amount for item in session["items"]] == [Decimal("9.99"), Decimal("9.99")]
    stored = await db_session.scalar(
        select(OrderModel.stripe_session_id).where(OrderModel.id == order["id"]).execution_options(
            populate_existing=True
        )
    )
    assert stored == session["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error, code",
    [(PaymentsNotConfiguredError("no key"), 503), (PaymentProviderError("card declined"), 502)],
)
async def test_checkout_errors(client, db_session, seed_database, buyer, payment_service_fake, error, code):
    _, headers = buyer
    order = await place_order(client, db_session, headers, count=1)
    payment_service_fake.error = error

    response = await client.post(f"{ORDERS_URL}{order['id']}/checkout/", headers=headers)

    assert response.status_code == code


@pytest.mark.asyncio
async def test_webhook_marks_order_paid_once(client, db_session, seed_database, buyer):
    _, headers = buyer
    order = await place_order(client, db_session, headers)
    body = completed_event(order["id"], amount_cents=1998)

    first = await send_webhook(client, body)
    repeat = await send_webhook(client, body)

    assert first.json() == {"received": True, "event_type": "checkout.session.completed", "handled": True}
    assert repeat.json()["handled"] is False
    assert (await client.get(f"{ORDERS_URL}{order['id']}/", headers=headers)).json()["status"] == "paid"
    payments = (await client.get(PAYMENTS_URL, headers=headers)).json()
    assert len(payments) == 1
    assert payments[0]["amount"] == "19.98"
    assert payments[0]["status"] == "successful"
    assert payments[0]["external_payment_id"] == "pi_cs_test_1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "build",
    [
        lambda order_id: completed_event(order_id, amount_cents=1),
        lambda order_id: completed_event(order_id, amount_cents=999, paid=False),
        lambda order_id: completed_event(99999, amount_cents=999),
        lambda order_id: json.dumps({"type": "checkout.session.expired", "data": {"object": {}}}).encode(),
    ],
    ids=["wrong-amount", "unpaid", "unknown-order", "other-event"],
)
async def test_webhook_ignores_events_that_do_not_pay_the_order(client, db_session, seed_database, buyer, build):
    _, headers = buyer
    order = await place_order(client, db_session, headers, count=1)

    response = await send_webhook(client, build(order["id"]))

    assert response.status_code == 200
    assert response.json()["handled"] is False
    assert (await client.get(f"{ORDERS_URL}{order['id']}/", headers=headers)).json()["status"] == "pending"
    assert await db_session.scalar(select(PaymentModel.id)) is None


@pytest.mark.asyncio
async def test_webhook_rejects_bad_signature(client):
    response = await send_webhook(client, completed_event(1, 999), signature="forged")

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid webhook signature or payload."


@pytest.mark.asyncio
async def test_bought_movie_cannot_be_added_again_and_is_listed(client, db_session, seed_database, buyer):
    _, headers = buyer
    order = await place_order(client, db_session, headers, count=1)
    await send_webhook(client, completed_event(order["id"], amount_cents=999))
    movie_id = order["items"][0]["movie_id"]

    again = await client.post(CART_ITEMS_URL, json={"movie_id": movie_id}, headers=headers)
    purchased = await client.get(f"{ORDERS_URL}purchased-movies/", headers=headers)

    assert again.status_code == 409
    assert again.json()["detail"] == "You have already purchased this movie."
    assert [movie["id"] for movie in purchased.json()["movies"]] == [movie_id]


@pytest.mark.asyncio
async def test_cancel_only_pending_orders(client, db_session, seed_database, buyer):
    _, headers = buyer
    order = await place_order(client, db_session, headers, count=1)

    canceled = await client.post(f"{ORDERS_URL}{order['id']}/cancel/", headers=headers)
    again = await client.post(f"{ORDERS_URL}{order['id']}/cancel/", headers=headers)
    pay_canceled = await client.post(f"{ORDERS_URL}{order['id']}/checkout/", headers=headers)

    assert canceled.json()["status"] == "canceled"
    assert again.status_code == 409
    assert again.json()["detail"] == "Only pending orders can be canceled; this one is canceled."
    assert pay_canceled.status_code == 409


@pytest.mark.asyncio
async def test_orders_are_private_but_admin_sees_all(client, db_session, seed_database, buyer, user_factory,
                                                     auth_headers):
    user, headers = buyer
    stranger = auth_headers(await user_factory(email="stranger@example.com"))
    admin = auth_headers(await user_factory(email="admin@example.com", group=UserGroupEnum.ADMIN))
    order = await place_order(client, db_session, headers, count=1)

    assert (await client.get(f"{ORDERS_URL}{order['id']}/", headers=stranger)).status_code == 404
    assert (await client.post(f"{ORDERS_URL}{order['id']}/cancel/", headers=stranger)).status_code == 404
    assert (await client.get(ORDERS_URL, headers=stranger)).json() == []
    assert (await client.get(f"{ORDERS_URL}{order['id']}/", headers=admin)).status_code == 200
    assert (await client.post(f"{ORDERS_URL}{order['id']}/checkout/", headers=admin)).status_code == 404

    all_orders = await client.get(f"{ORDERS_URL}admin/", params={"status": "pending", "user_id": user.id},
                                  headers=admin)
    assert [o["id"] for o in all_orders.json()] == [order["id"]]
    paid_only = await client.get(f"{ORDERS_URL}admin/", params={"status": "paid"}, headers=admin)
    assert paid_only.json() == []
    by_date = await client.get(f"{ORDERS_URL}admin/", params={"date_from": "2000-01-01", "date_to": "2999-01-01"},
                               headers=admin)
    assert len(by_date.json()) == 1
    assert (await client.get(f"{ORDERS_URL}admin/", headers=stranger)).status_code == 403


@pytest.mark.asyncio
async def test_ordered_movie_cannot_be_deleted(client, db_session, seed_database, buyer, moderator_headers):
    _, headers = buyer
    order = await place_order(client, db_session, headers, count=1)

    response = await client.delete(f"/api/v1/theater/movies/{order['items'][0]['movie_id']}/",
                                   headers=moderator_headers)

    assert response.status_code == 409
    assert response.json()["detail"] == "The movie has been ordered by users and cannot be deleted."


@pytest.mark.asyncio
async def test_orders_need_token(client):
    assert (await client.post(ORDERS_URL)).status_code == 401
    assert (await client.get(ORDERS_URL)).status_code == 401
    assert (await client.get(PAYMENTS_URL)).status_code == 401
