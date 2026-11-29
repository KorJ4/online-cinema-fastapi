from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import select

from database import ActivationTokenModel, PasswordResetTokenModel, RefreshTokenModel
from tasks import celery_app
from tasks import tokens as token_tasks

NOW = datetime.now(timezone.utc)
PAST = NOW - timedelta(minutes=1)
FUTURE = NOW + timedelta(hours=1)


async def remaining_tokens(db_session, model) -> list[str]:
    db_session.expire_all()
    return list((await db_session.execute(select(model.token).order_by(model.token))).scalars())


@pytest.mark.asyncio
async def test_delete_expired_tokens_removes_only_expired_rows(db_session, user_factory):
    alice = await user_factory(email="alice@example.com", is_active=False)
    bob = await user_factory(email="bob@example.com", is_active=False)
    db_session.add_all([
        ActivationTokenModel(user_id=alice.id, token="act-old", expires_at=PAST),
        ActivationTokenModel(user_id=bob.id, token="act-new", expires_at=FUTURE),
        PasswordResetTokenModel(user_id=alice.id, token="reset-old", expires_at=PAST),
        PasswordResetTokenModel(user_id=bob.id, token="reset-new", expires_at=FUTURE),
        RefreshTokenModel(user_id=alice.id, token="refresh-old-1", expires_at=PAST),
        RefreshTokenModel(user_id=alice.id, token="refresh-old-2", expires_at=PAST - timedelta(days=3)),
        RefreshTokenModel(user_id=bob.id, token="refresh-new", expires_at=FUTURE),
    ])
    await db_session.commit()

    deleted = await token_tasks.delete_expired_tokens(db_session, now=NOW)

    assert deleted == {"activation_tokens": 1, "password_reset_tokens": 1, "refresh_tokens": 2}
    assert await remaining_tokens(db_session, ActivationTokenModel) == ["act-new"]
    assert await remaining_tokens(db_session, PasswordResetTokenModel) == ["reset-new"]
    assert await remaining_tokens(db_session, RefreshTokenModel) == ["refresh-new"]


@pytest.mark.asyncio
async def test_delete_expired_tokens_with_nothing_to_delete(db_session, user_factory):
    user = await user_factory(is_active=False)
    db_session.add(ActivationTokenModel(user_id=user.id, token="fresh", expires_at=FUTURE))
    await db_session.commit()

    deleted = await token_tasks.delete_expired_tokens(db_session)

    assert deleted == {"activation_tokens": 0, "password_reset_tokens": 0, "refresh_tokens": 0}
    assert await remaining_tokens(db_session, ActivationTokenModel) == ["fresh"]


def test_beat_schedules_cleanup_every_hour():
    entry = celery_app.conf.beat_schedule["delete-expired-tokens"]

    assert entry["task"] == "tasks.tokens.delete_expired_tokens_task"
    assert entry["schedule"] == 60 * 60
    assert entry["task"] in celery_app.tasks


def test_celery_task_runs_cleanup_and_returns_counts():
    counts = {"activation_tokens": 3, "password_reset_tokens": 0, "refresh_tokens": 5}

    async def fake_cleanup() -> dict[str, int]:
        return counts

    with patch.object(token_tasks, "_cleanup_with_new_session", fake_cleanup):
        result = token_tasks.delete_expired_tokens_task.run()

    assert result == counts


def test_run_async_reuses_one_event_loop():
    async def current_loop_id() -> int:
        import asyncio
        return id(asyncio.get_running_loop())

    assert token_tasks.run_async(current_loop_id()) == token_tasks.run_async(current_loop_id())


@pytest.mark.asyncio
async def test_cleanup_opens_its_own_session(db_session, user_factory):
    user = await user_factory(is_active=False)
    db_session.add(RefreshTokenModel(user_id=user.id, token="stale", expires_at=PAST))
    await db_session.commit()

    deleted = await token_tasks._cleanup_with_new_session()

    assert deleted["refresh_tokens"] == 1
    assert await remaining_tokens(db_session, RefreshTokenModel) == []
