from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select

from database import ActivationTokenModel, RefreshTokenModel, UserModel

REGISTER_URL = "/api/v1/accounts/register/"
ACTIVATE_URL = "/api/v1/accounts/activate/"
RESEND_URL = "/api/v1/accounts/activate/resend/"
LOGIN_URL = "/api/v1/accounts/login/"
REFRESH_URL = "/api/v1/accounts/refresh/"
LOGOUT_URL = "/api/v1/accounts/logout/"
LOGOUT_ALL_URL = "/api/v1/accounts/logout-all/"

PASSWORD = "StrongPass123!"
RESEND_MESSAGE = (
    "If an account with this email exists and is not activated yet, "
    "a new activation link has been sent."
)


def link_params(link: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlparse(link).query).items()}


async def get_activation_token(db_session, email: str) -> ActivationTokenModel | None:
    db_session.expire_all()
    stmt = select(ActivationTokenModel).join(UserModel).where(UserModel.email == email)
    return (await db_session.execute(stmt)).scalars().first()


async def login(client, email: str) -> dict:
    response = await client.post(LOGIN_URL, json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_registration_email_contains_email_and_token(client, db_session, seed_user_groups, email_sender_stub):
    email_sender_stub.send_activation_email = AsyncMock()

    response = await client.post(REGISTER_URL, json={"email": "new@example.com", "password": PASSWORD})

    assert response.status_code == 201
    token = await get_activation_token(db_session, "new@example.com")
    sent_email, sent_link = email_sender_stub.send_activation_email.await_args.args
    assert sent_email == "new@example.com"
    assert sent_link.startswith("http://127.0.0.1/accounts/activate/?")
    assert link_params(sent_link) == {"email": "new@example.com", "token": token.token}


@pytest.mark.asyncio
async def test_resend_replaces_token_and_only_new_token_activates(
        client, db_session, seed_user_groups, email_sender_stub
):
    await client.post(REGISTER_URL, json={"email": "late@example.com", "password": PASSWORD})
    old_token = (await get_activation_token(db_session, "late@example.com")).token
    email_sender_stub.send_activation_email = AsyncMock()

    response = await client.post(RESEND_URL, json={"email": "late@example.com"})

    assert response.status_code == 200
    assert response.json() == {"message": RESEND_MESSAGE}
    new_record = await get_activation_token(db_session, "late@example.com")
    assert new_record.token != old_token
    expires_at = new_record.expires_at.replace(tzinfo=timezone.utc)
    assert timedelta(hours=23) < expires_at - datetime.now(timezone.utc) <= timedelta(hours=24)
    sent_link = email_sender_stub.send_activation_email.await_args.args[1]
    assert link_params(sent_link)["token"] == new_record.token

    old_try = await client.post(ACTIVATE_URL, json={"email": "late@example.com", "token": old_token})
    assert old_try.status_code == 400
    new_try = await client.post(ACTIVATE_URL, json={"email": "late@example.com", "token": new_record.token})
    assert new_try.status_code == 200


@pytest.mark.asyncio
async def test_resend_after_token_expired(client, db_session, seed_user_groups):
    await client.post(REGISTER_URL, json={"email": "expired@example.com", "password": PASSWORD})
    record = await get_activation_token(db_session, "expired@example.com")
    record.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    await db_session.commit()

    expired_try = await client.post(ACTIVATE_URL, json={"email": "expired@example.com", "token": record.token})
    assert expired_try.status_code == 400

    await client.post(RESEND_URL, json={"email": "expired@example.com"})
    fresh = await get_activation_token(db_session, "expired@example.com")
    response = await client.post(ACTIVATE_URL, json={"email": "expired@example.com", "token": fresh.token})

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_resend_creates_token_when_none_exists(client, db_session, user_factory, email_sender_stub):
    await user_factory(email="notoken@example.com", is_active=False)
    email_sender_stub.send_activation_email = AsyncMock()

    response = await client.post(RESEND_URL, json={"email": "notoken@example.com"})

    assert response.status_code == 200
    assert await get_activation_token(db_session, "notoken@example.com") is not None
    email_sender_stub.send_activation_email.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("email, active", [("active@example.com", True), ("ghost@example.com", None)])
async def test_resend_gives_same_answer_without_sending_email(
        client, user_factory, email_sender_stub, email, active
):
    if active:
        await user_factory(email=email, is_active=True)
    email_sender_stub.send_activation_email = AsyncMock()

    response = await client.post(RESEND_URL, json={"email": email})

    assert response.status_code == 200
    assert response.json() == {"message": RESEND_MESSAGE}
    email_sender_stub.send_activation_email.assert_not_awaited()


@pytest.mark.asyncio
async def test_resend_validates_email_format(client):
    response = await client.post(RESEND_URL, json={"email": "not-an-email"})

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_logout_revokes_refresh_token(client, db_session, user_factory):
    await user_factory(email="bye@example.com")
    tokens = await login(client, "bye@example.com")

    response = await client.post(LOGOUT_URL, json={"refresh_token": tokens["refresh_token"]})

    assert response.status_code == 200
    assert response.json() == {"message": "Logged out successfully."}
    refresh = await client.post(REFRESH_URL, json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 401
    assert refresh.json()["detail"] == "Refresh token not found."
    second_logout = await client.post(LOGOUT_URL, json={"refresh_token": tokens["refresh_token"]})
    assert second_logout.status_code == 401


@pytest.mark.asyncio
async def test_logout_keeps_other_sessions(client, db_session, user_factory):
    await user_factory(email="two@example.com")
    phone = await login(client, "two@example.com")
    laptop = await login(client, "two@example.com")

    await client.post(LOGOUT_URL, json={"refresh_token": phone["refresh_token"]})

    refresh = await client.post(REFRESH_URL, json={"refresh_token": laptop["refresh_token"]})
    assert refresh.status_code == 200


@pytest.mark.asyncio
async def test_logout_unknown_token(client):
    response = await client.post(LOGOUT_URL, json={"refresh_token": "unknown"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Refresh token not found."


@pytest.mark.asyncio
async def test_logout_all_revokes_only_own_sessions(client, db_session, user_factory, auth_headers):
    owner = await user_factory(email="owner@example.com")
    other = await user_factory(email="other@example.com")
    first = await login(client, "owner@example.com")
    await login(client, "owner@example.com")
    other_tokens = await login(client, "other@example.com")

    response = await client.post(LOGOUT_ALL_URL, headers=auth_headers(owner))

    assert response.status_code == 200
    assert response.json() == {"message": "Revoked 2 session(s)."}
    owner_left = await db_session.scalar(
        select(func.count(RefreshTokenModel.id)).where(RefreshTokenModel.user_id == owner.id)
    )
    assert owner_left == 0
    assert (await client.post(REFRESH_URL, json={"refresh_token": first["refresh_token"]})).status_code == 401
    other_refresh = await client.post(REFRESH_URL, json={"refresh_token": other_tokens["refresh_token"]})
    assert other_refresh.status_code == 200
    assert other.id != owner.id


@pytest.mark.asyncio
async def test_logout_all_requires_access_token(client):
    response = await client.post(LOGOUT_ALL_URL)

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_two_logins_in_the_same_second_get_different_tokens(client, user_factory):
    await user_factory(email="fast@example.com")

    first = await login(client, "fast@example.com")
    second = await login(client, "fast@example.com")

    assert first["refresh_token"] != second["refresh_token"]
    assert first["access_token"] != second["access_token"]
