"""
Comments on movies: threads with replies, likes of comments, deleting.

Replying to someone's comment or liking it creates a notification for the comment's author.
"""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    CommentLikeModel,
    CommentModel,
    MovieModel,
    NotificationModel,
    NotificationTypeEnum,
    UserGroupEnum,
    UserModel,
    get_db
)
from routes.engagement import get_movie_or_404
from schemas.comments import CommentCreateSchema, CommentLikeResponseSchema, CommentSchema
from security.dependencies import get_current_user

router = APIRouter()

UNAUTHORIZED = {401: {"description": "Missing, invalid or expired access token."}}


async def get_comment_or_404(db: AsyncSession, comment_id: int) -> CommentModel:
    comment = await db.get(CommentModel, comment_id)
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found.")
    return comment


def notify(
        db: AsyncSession,
        recipient_id: int,
        actor_id: int,
        kind: NotificationTypeEnum,
        message: str,
        comment: CommentModel,
) -> None:
    """
    Add a notification to the session unless people react to their own comments.
    """
    if recipient_id == actor_id:
        return
    db.add(
        NotificationModel(
            user_id=recipient_id,
            type=kind,
            message=message[:255],
            movie_id=comment.movie_id,
            comment_id=comment.id,
        )
    )


async def count_likes(db: AsyncSession, comment_id: int) -> int:
    return await db.scalar(
        select(func.count(CommentLikeModel.id)).where(CommentLikeModel.comment_id == comment_id)
    ) or 0


def to_schema(comment: CommentModel, likes: int = 0) -> CommentSchema:
    return CommentSchema(
        id=comment.id,
        movie_id=comment.movie_id,
        author_id=comment.user_id,
        parent_id=comment.parent_id,
        text=comment.text,
        created_at=comment.created_at,
        likes=likes,
    )


@router.get(
    "/movies/{movie_id}/comments/",
    response_model=list[CommentSchema],
    summary="Comments of a movie as threads",
    description=(
        "Top-level comments (oldest first). Each comment has `likes` and `replies`, "
        "and every reply can have its own `replies`."
    ),
    responses={404: {"description": "Movie with the given ID was not found."}},
)
async def list_comments(movie_id: int, db: AsyncSession = Depends(get_db)) -> list[CommentSchema]:
    """
    Load all comments of the movie with two queries and build the tree in Python.
    """
    await get_movie_or_404(db, movie_id)
    comments = (
        await db.execute(
            select(CommentModel)
            .where(CommentModel.movie_id == movie_id)
            .order_by(CommentModel.created_at, CommentModel.id)
        )
    ).scalars().all()
    like_rows = (
        await db.execute(
            select(CommentLikeModel.comment_id, func.count(CommentLikeModel.id))
            .join(CommentModel, CommentModel.id == CommentLikeModel.comment_id)
            .where(CommentModel.movie_id == movie_id)
            .group_by(CommentLikeModel.comment_id)
        )
    ).all()
    likes = dict(like_rows)

    nodes = {comment.id: to_schema(comment, likes.get(comment.id, 0)) for comment in comments}
    roots: list[CommentSchema] = []
    for comment in comments:
        node = nodes[comment.id]
        if comment.parent_id is None:
            roots.append(node)
        else:
            nodes[comment.parent_id].replies.append(node)
    return roots


@router.post(
    "/movies/{movie_id}/comments/",
    response_model=CommentSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Write a comment or reply to one",
    description=(
        'Body `{"text": "..."}` starts a new thread. Add `parent_id` to answer an existing comment '
        "of the same movie — its author gets a `comment_reply` notification."
    ),
    responses={
        **UNAUTHORIZED,
        400: {"description": "`parent_id` belongs to another movie."},
        404: {"description": "Movie or parent comment not found."},
    },
)
async def create_comment(
        movie_id: int,
        data: CommentCreateSchema,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> CommentSchema:
    movie = await get_movie_or_404(db, movie_id)
    parent = None
    if data.parent_id is not None:
        parent = await get_comment_or_404(db, data.parent_id)
        if parent.movie_id != movie_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The parent comment belongs to another movie.",
            )

    comment = CommentModel(movie_id=movie_id, user_id=user.id, parent_id=data.parent_id, text=data.text)
    db.add(comment)
    await db.flush()
    if parent is not None:
        notify(
            db,
            recipient_id=parent.user_id,
            actor_id=user.id,
            kind=NotificationTypeEnum.COMMENT_REPLY,
            message=f"Someone replied to your comment on '{movie.name}'.",
            comment=comment,
        )
    await db.commit()
    await db.refresh(comment)
    return to_schema(comment)


@router.delete(
    "/comments/{comment_id}/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a comment",
    description="The author can delete their comment; moderators and admins can delete any. Replies go with it.",
    responses={
        **UNAUTHORIZED,
        403: {"description": "This is someone else's comment."},
        404: {"description": "Comment not found."},
    },
)
async def delete_comment(
        comment_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> Response:
    comment = await get_comment_or_404(db, comment_id)
    is_staff = user.group.name in (UserGroupEnum.MODERATOR, UserGroupEnum.ADMIN)
    if comment.user_id != user.id and not is_staff:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can delete only your own comments.")

    # Delete the whole branch explicitly: SQLite (tests) does not enforce ON DELETE CASCADE by default.
    branch = [comment.id]
    frontier = [comment.id]
    while frontier:
        children = (
            await db.execute(select(CommentModel.id).where(CommentModel.parent_id.in_(frontier)))
        ).scalars().all()
        branch.extend(children)
        frontier = list(children)
    await db.execute(delete(CommentLikeModel).where(CommentLikeModel.comment_id.in_(branch)))
    await db.execute(delete(NotificationModel).where(NotificationModel.comment_id.in_(branch)))
    await db.execute(delete(CommentModel).where(CommentModel.id.in_(branch)))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/comments/{comment_id}/like/",
    response_model=CommentLikeResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Like a comment",
    description="The comment's author gets a `comment_like` notification (not for liking your own comment).",
    responses={
        **UNAUTHORIZED,
        404: {"description": "Comment not found."},
        409: {"description": "You already liked this comment."},
    },
)
async def like_comment(
        comment_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> CommentLikeResponseSchema:
    comment = await get_comment_or_404(db, comment_id)
    db.add(CommentLikeModel(comment_id=comment_id, user_id=user.id))
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You already liked this comment.")

    movie_name = await db.scalar(select(MovieModel.name).where(MovieModel.id == comment.movie_id))
    notify(
        db,
        recipient_id=comment.user_id,
        actor_id=user.id,
        kind=NotificationTypeEnum.COMMENT_LIKE,
        message=f"Someone liked your comment on '{movie_name}'.",
        comment=comment,
    )
    await db.commit()
    return CommentLikeResponseSchema(comment_id=comment_id, likes=await count_likes(db, comment_id))


@router.delete(
    "/comments/{comment_id}/like/",
    response_model=CommentLikeResponseSchema,
    summary="Remove my like from a comment",
    responses={**UNAUTHORIZED, 404: {"description": "Comment not found or not liked by you."}},
)
async def unlike_comment(
        comment_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> CommentLikeResponseSchema:
    like = await db.scalar(
        select(CommentLikeModel).where(CommentLikeModel.comment_id == comment_id, CommentLikeModel.user_id == user.id)
    )
    if like is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="You have not liked this comment.")
    await db.delete(like)
    await db.commit()
    return CommentLikeResponseSchema(comment_id=comment_id, likes=await count_likes(db, comment_id))
