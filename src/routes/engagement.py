"""
Reactions (like / dislike), ratings (1–10) and favorites of movies.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database import (
    FavoriteMovieModel,
    MovieModel,
    MovieRatingModel,
    MovieReactionModel,
    ReactionEnum,
    UserModel,
    get_db
)
from routes.movie_filters import MovieFilters, apply_movie_filters, get_movie_filters
from routes.movies import paginate_movies
from schemas import MovieListResponseSchema
from schemas.accounts import MessageResponseSchema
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


@router.post(
    "/movies/{movie_id}/favorite/",
    response_model=MessageResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Add a movie to my favorites",
    responses={**AUTH_RESPONSES, 409: {"description": "The movie is already in your favorites."}},
)
async def add_favorite(
        movie_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> MessageResponseSchema:
    await get_movie_or_404(db, movie_id)
    db.add(FavoriteMovieModel(user_id=user.id, movie_id=movie_id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The movie is already in your favorites.")
    return MessageResponseSchema(message="Movie added to favorites.")


@router.delete(
    "/movies/{movie_id}/favorite/",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a movie from my favorites",
    responses={**AUTH_RESPONSES, 404: {"description": "The movie is not in your favorites."}},
)
async def remove_favorite(
        movie_id: int,
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> Response:
    favorite = await db.scalar(
        select(FavoriteMovieModel).where(
            FavoriteMovieModel.user_id == user.id, FavoriteMovieModel.movie_id == movie_id
        )
    )
    if favorite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The movie is not in your favorites.")
    await db.delete(favorite)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/favorites/",
    response_model=MovieListResponseSchema,
    summary="My favorite movies",
    description=(
        "Paginated list of my favorites with the same `search`, filter and `sort_by` parameters as "
        "`GET /theater/movies/`. An empty list is a normal answer here (no 404)."
    ),
    responses={401: AUTH_RESPONSES[401]},
)
async def list_favorites(
        page: int = Query(1, ge=1, description="Page number (1-based index)"),
        per_page: int = Query(10, ge=1, le=20, description="Number of items per page"),
        filters: MovieFilters = Depends(get_movie_filters),
        db: AsyncSession = Depends(get_db),
        user: UserModel = Depends(get_current_user),
) -> MovieListResponseSchema:
    stmt = (
        select(MovieModel)
        .join(FavoriteMovieModel, FavoriteMovieModel.movie_id == MovieModel.id)
        .where(FavoriteMovieModel.user_id == user.id)
    )
    return await paginate_movies(
        db=db,
        stmt=apply_movie_filters(stmt, filters),
        filters=filters,
        page=page,
        per_page=per_page,
        base_path="/theater/favorites/",
        empty_ok=True,
    )
