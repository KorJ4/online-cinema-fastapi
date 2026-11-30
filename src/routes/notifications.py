"""
In-app notifications of the current user (replies to and likes of their comments).
"""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from database import NotificationModel, UserModel, get_db
from schemas.accounts import MessageResponseSchema
from schemas.comments import NotificationListSchema, NotificationSchema
from security.dependencies import get_current_user

router = APIRouter()

UNAUTHORIZED = {401: {"description": "Missing, invalid or expired access token."}}


@router.get(
    "/",
    response_model=NotificationListSchema,
    summary="My notifications",
    description="Newest first. `unread_only=true` hides the ones already read. `unread_count` is always the total.",
    responses=UNAUTHORIZED,
)
async def list_notifications(
        unread_only: bool = Query(False, description="Show only unread notifications."),
        limit: int = Query(50, ge=1, le=100, description="How many notifications to return."),
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> NotificationListSchema:
    stmt = select(NotificationModel).where(NotificationModel.user_id == user.id)
    if unread_only:
        stmt = stmt.where(NotificationModel.is_read.is_(False))
    notifications = (
        await db.execute(stmt.order_by(NotificationModel.created_at.desc(), NotificationModel.id.desc()).limit(limit))
    ).scalars().all()
    unread_count = await db.scalar(
        select(func.count(NotificationModel.id)).where(
            NotificationModel.user_id == user.id, NotificationModel.is_read.is_(False)
        )
    )
    return NotificationListSchema(
        unread_count=unread_count or 0,
        notifications=[NotificationSchema.model_validate(item) for item in notifications],
    )


@router.post(
    "/{notification_id}/read/",
    response_model=NotificationSchema,
    summary="Mark one notification as read",
    responses={**UNAUTHORIZED, 404: {"description": "No such notification among yours."}},
)
async def mark_notification_read(
        notification_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> NotificationSchema:
    notification = await db.get(NotificationModel, notification_id)
    if notification is None or notification.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found.")
    notification.is_read = True
    await db.commit()
    await db.refresh(notification)
    return NotificationSchema.model_validate(notification)


@router.post(
    "/read-all/",
    response_model=MessageResponseSchema,
    summary="Mark all my notifications as read",
    responses=UNAUTHORIZED,
)
async def mark_all_notifications_read(
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> MessageResponseSchema:
    result = await db.execute(
        update(NotificationModel)
        .where(NotificationModel.user_id == user.id, NotificationModel.is_read.is_(False))
        .values(is_read=True)
    )
    await db.commit()
    return MessageResponseSchema(message=f"Marked {result.rowcount} notification(s) as read.")
