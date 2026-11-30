"""
Reactions (like / dislike) and ratings (1–10) of movies.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    MovieModel,
    MovieRatingModel,
    MovieReactionModel,
    ReactionEnum,
    UserModel,
    get_db
)
from schemas.engagement import MovieStatsSchema, RatingRequestSchema, ReactionRequestSchema
from security.dependencies import get_current_user, get_current_user_optional

router = APIRouter()

AUTH_RESPONSES = {
    401: {"description": "Missing, invalid or expired access token."},
    404: {"description": "Movie with the given ID was not found."},
}


async def get_movie_or_404(db: AsyncSession, movie_id: int) -> MovieModel:
    movie = await db.get(MovieModel, movie_id)
    if movie is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Movie with the given ID was not found.")
    return movie


async def build_movie_stats(db: AsyncSession, movie_id: int, user: Optional[UserModel] = None) -> MovieStatsSchema:
    """
    Count likes/dislikes and average the ratings; add the caller's own reaction and rating if known.
    """
    reaction_rows = (
        await db.execute(
            select(MovieReactionModel.reaction, func.count(MovieReactionModel.id))
            .where(MovieReactionModel.movie_id == movie_id)
            .group_by(MovieReactionModel.reaction)
        )
    ).all()
    reactions = {reaction: count for reaction, count in reaction_rows}

    average, ratings_count = (
        await db.execute(
            select(func.avg(MovieRatingModel.rating), func.count(MovieRatingModel.id))
            .where(MovieRatingModel.movie_id == movie_id)
        )
    ).one()

    my_reaction = my_rating = None
    if user is not None:
        my_reaction = await db.scalar(
            select(MovieReactionModel.reaction).where(
                MovieReactionModel.movie_id == movie_id, MovieReactionModel.user_id == user.id
            )
        )
        my_rating = await db.scalar(
            select(MovieRatingModel.rating).where(
                MovieRatingModel.movie_id == movie_id, MovieRatingModel.user_id == user.id
            )
        )

    return MovieStatsSchema(
        movie_id=movie_id,
        likes=reactions.get(ReactionEnum.LIKE, 0),
        dislikes=reactions.get(ReactionEnum.DISLIKE, 0),
        average_rating=round(float(average), 2) if average is not None else None,
        ratings_count=ratings_count,
        my_reaction=my_reaction,
        my_rating=my_rating,
    )


@router.get(
    "/movies/{movie_id}/stats/",
    response_model=MovieStatsSchema,
    summary="Likes, dislikes and rating of a movie",
    description=(
        "Public counters of a movie. Send an access token to also get `my_reaction` and `my_rating`."
    ),
    responses={404: AUTH_RESPONSES[404]},
)
async def get_movie_stats(
        movie_id: int,
        db: AsyncSession = Depends(get_db),
        user: Optional[UserModel] = Depends(get_current_user_optional),
) -> MovieStatsSchema:
    await get_movie_or_404(db, movie_id)
    return await build_movie_stats(db, movie_id, user)


@router.put(
    "/movies/{movie_id}/reaction/",
    response_model=MovieStatsSchema,
    summary="Like or dislike a movie",
    description=(
        'Body `{"reaction": "like"}` or `{"reaction": "dislike"}`. '
        "A user has at most one reaction per movie: sending another one replaces it. "
        "Returns the updated counters."
    ),
    responses=AUTH_RESPONSES,
)
async def set_reaction(
        movie_id: int,
        data: ReactionRequestSchema,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> MovieStatsSchema:
    await get_movie_or_404(db, movie_id)
    existing = await db.scalar(
        select(MovieReactionModel).where(
            MovieReactionModel.movie_id == movie_id, MovieReactionModel.user_id == user.id
        )
    )
    if existing is None:
        db.add(MovieReactionModel(user_id=user.id, movie_id=movie_id, reaction=data.reaction))
    else:
        existing.reaction = data.reaction
    await db.commit()
    return await build_movie_stats(db, movie_id, user)


@router.delete(
    "/movies/{movie_id}/reaction/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove my like / dislike",
    responses={**AUTH_RESPONSES, 404: {"description": "Movie not found or you have no reaction on it."}},
)
async def delete_reaction(
        movie_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> Response:
    existing = await db.scalar(
        select(MovieReactionModel).where(
            MovieReactionModel.movie_id == movie_id, MovieReactionModel.user_id == user.id
        )
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="You have no reaction on this movie.")
    await db.delete(existing)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put(
    "/movies/{movie_id}/rating/",
    response_model=MovieStatsSchema,
    summary="Rate a movie from 1 to 10",
    description='Body `{"rating": 8}`. Rating again replaces your previous rating. Returns the updated counters.',
    responses={**AUTH_RESPONSES, 422: {"description": "Rating is not a whole number from 1 to 10."}},
)
async def set_rating(
        movie_id: int,
        data: RatingRequestSchema,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> MovieStatsSchema:
    await get_movie_or_404(db, movie_id)
    existing = await db.scalar(
        select(MovieRatingModel).where(MovieRatingModel.movie_id == movie_id, MovieRatingModel.user_id == user.id)
    )
    if existing is None:
        db.add(MovieRatingModel(user_id=user.id, movie_id=movie_id, rating=data.rating))
    else:
        existing.rating = data.rating
    await db.commit()
    return await build_movie_stats(db, movie_id, user)


@router.delete(
    "/movies/{movie_id}/rating/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove my rating",
    responses={**AUTH_RESPONSES, 404: {"description": "Movie not found or you have not rated it."}},
)
async def delete_rating(
        movie_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> Response:
    existing = await db.scalar(
        select(MovieRatingModel).where(MovieRatingModel.movie_id == movie_id, MovieRatingModel.user_id == user.id)
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="You have not rated this movie.")
    await db.delete(existing)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
