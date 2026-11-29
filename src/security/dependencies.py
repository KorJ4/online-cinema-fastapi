from typing import Awaitable, Callable, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from config import get_jwt_auth_manager
from database import get_db, UserModel, UserGroupEnum
from exceptions import BaseSecurityError
from security.interfaces import JWTAuthManagerInterface

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Paste the `access_token` returned by `POST /api/v1/accounts/login/`.",
)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
        db: AsyncSession = Depends(get_db),
        jwt_manager: JWTAuthManagerInterface = Depends(get_jwt_auth_manager),
) -> UserModel:
    """
    Resolve the authenticated user from the `Authorization: Bearer <access_token>` header.

    Raises:
        HTTPException 401: the header is missing, the token is invalid or expired,
            or the user does not exist / is not activated.
    """
    if credentials is None:
        raise _unauthorized("Authorization header is missing")

    try:
        payload = jwt_manager.decode_access_token(credentials.credentials)
    except BaseSecurityError as error:
        raise _unauthorized(str(error))

    stmt = (
        select(UserModel)
        .options(joinedload(UserModel.group))
        .where(UserModel.id == payload.get("user_id"))
    )
    user = (await db.execute(stmt)).scalars().first()
    if user is None or not user.is_active:
        raise _unauthorized("User not found or not activated.")
    return user


async def get_current_user_optional(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
        db: AsyncSession = Depends(get_db),
        jwt_manager: JWTAuthManagerInterface = Depends(get_jwt_auth_manager),
) -> Optional[UserModel]:
    """
    Like `get_current_user`, but anonymous requests get `None` instead of 401.

    A token that is present but invalid is still rejected, so mistakes do not pass silently.
    """
    if credentials is None:
        return None
    return await get_current_user(credentials=credentials, db=db, jwt_manager=jwt_manager)


def require_groups(*groups: UserGroupEnum) -> Callable[..., Awaitable[UserModel]]:
    """
    Build a dependency that lets only users from the given groups through.

    Example:
        `user: UserModel = Depends(require_groups(UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN))`
    """

    async def dependency(user: UserModel = Depends(get_current_user)) -> UserModel:
        if user.group.name not in groups:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return user

    return dependency


require_staff = require_groups(UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN)
require_admin = require_groups(UserGroupEnum.ADMIN)
