from datetime import timedelta

import pytest

from database import UserGroupEnum

ME_URL = "/api/v1/accounts/me/"


@pytest.mark.asyncio
async def test_me_requires_authorization_header(client):
    response = await client.get(ME_URL)

    assert response.status_code == 401
    assert response.json()["detail"] == "Authorization header is missing"
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_me_rejects_non_bearer_scheme(client):
    response = await client.get(ME_URL, headers={"Authorization": "Basic abc"})

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_me_rejects_invalid_token(client):
    response = await client.get(ME_URL, headers={"Authorization": "Bearer not-a-jwt"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token."


@pytest.mark.asyncio
async def test_me_rejects_expired_token(client, user_factory, jwt_manager):
    user = await user_factory()
    token = jwt_manager.create_access_token({"user_id": user.id}, expires_delta=timedelta(minutes=-1))

    response = await client.get(ME_URL, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Token has expired."


@pytest.mark.asyncio
async def test_me_rejects_inactive_user(client, user_factory, auth_headers):
    user = await user_factory(is_active=False)

    response = await client.get(ME_URL, headers=auth_headers(user))

    assert response.status_code == 401
    assert response.json()["detail"] == "User not found or not activated."


@pytest.mark.asyncio
async def test_me_rejects_token_of_deleted_user(client, jwt_manager, seed_user_groups):
    token = jwt_manager.create_access_token({"user_id": 999})

    response = await client.get(ME_URL, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("group", list(UserGroupEnum))
async def test_me_returns_current_user_with_group(client, user_factory, auth_headers, group):
    user = await user_factory(email=f"{group.value}@example.com", group=group)

    response = await client.get(ME_URL, headers=auth_headers(user))

    assert response.status_code == 200
    assert response.json() == {
        "id": user.id,
        "email": user.email,
        "is_active": True,
        "group": group.value,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "group, allowed",
    [
        (UserGroupEnum.USER, False),
        (UserGroupEnum.MODERATOR, True),
        (UserGroupEnum.ADMIN, True),
    ],
)
async def test_require_staff_lets_only_moderators_and_admins(group, allowed):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from security.dependencies import require_staff

    user = SimpleNamespace(group=SimpleNamespace(name=group))
    if allowed:
        assert await require_staff(user=user) is user
    else:
        with pytest.raises(HTTPException) as error:
            await require_staff(user=user)
        assert error.value.status_code == 403
