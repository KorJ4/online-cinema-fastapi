from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from database import UserGroupEnum
from security.dependencies import require_admin, require_staff


def make_user(group: UserGroupEnum) -> SimpleNamespace:
    return SimpleNamespace(group=SimpleNamespace(name=group))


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
    user = make_user(group)
    if allowed:
        assert await require_staff(user=user) is user
    else:
        with pytest.raises(HTTPException) as error:
            await require_staff(user=user)
        assert error.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("group", [UserGroupEnum.USER, UserGroupEnum.MODERATOR])
async def test_require_admin_blocks_everyone_but_admins(group):
    with pytest.raises(HTTPException) as error:
        await require_admin(user=make_user(group))
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_require_admin_lets_admin_through():
    user = make_user(UserGroupEnum.ADMIN)
    assert await require_admin(user=user) is user
