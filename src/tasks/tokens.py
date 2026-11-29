import asyncio
import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import Coroutine, Optional, TypeVar

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    ActivationTokenModel,
    PasswordResetTokenModel,
    RefreshTokenModel,
    get_db_contextmanager
)
from tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

TOKEN_MODELS = (ActivationTokenModel, PasswordResetTokenModel, RefreshTokenModel)

ResultT = TypeVar("ResultT")


async def delete_expired_tokens(session: AsyncSession, now: Optional[datetime] = None) -> dict[str, int]:
    """
    Delete activation, password reset and refresh tokens whose ``expires_at`` is in the past.

    Returns how many rows were deleted per table, e.g. ``{"activation_tokens": 2, ...}``.
    """
    now = now or datetime.now(timezone.utc)
    deleted: dict[str, int] = {}
    for model in TOKEN_MODELS:
        result = await session.execute(delete(model).where(model.expires_at < now))
        deleted[model.__tablename__] = result.rowcount
    await session.commit()
    return deleted


async def _cleanup_with_new_session() -> dict[str, int]:
    async with get_db_contextmanager() as session:
        return await delete_expired_tokens(session)


@lru_cache(maxsize=1)
def _event_loop() -> asyncio.AbstractEventLoop:
    """
    One event loop per worker process.

    Celery tasks are synchronous functions. ``asyncio.run()`` would create and close a new loop
    every time, while the async database engine keeps pooled connections bound to the first loop.
    Reusing one loop keeps those connections valid between task runs.
    """
    return asyncio.new_event_loop()


def run_async(coroutine: Coroutine[object, object, ResultT]) -> ResultT:
    return _event_loop().run_until_complete(coroutine)


@celery_app.task(name="tasks.tokens.delete_expired_tokens_task")
def delete_expired_tokens_task() -> dict[str, int]:
    """
    Periodic task (scheduled by celery beat) that removes expired tokens.
    """
    deleted = run_async(_cleanup_with_new_session())
    logger.info("Expired tokens deleted: %s", deleted)
    return deleted
