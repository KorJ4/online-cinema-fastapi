"""
Search, filters and sorting for movie lists.

The same `MovieFilters` dependency is reused by every endpoint that returns a list of movies
(the catalog now, favorites later), so all of them accept exactly the same query parameters.
"""
import datetime
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Optional
from urllib.parse import urlencode

from fastapi import HTTPException, Query, status
from sqlalchemy import ColumnElement, Select, func, or_, select

from database import (
    ActorModel,
    CountryModel,
    GenreModel,
    LanguageModel,
    MovieModel,
    MovieRatingModel,
    MovieReactionModel,
    ReactionEnum
)
from database.models.movies import MovieStatusEnum


class MovieSortField(str, Enum):
    ID = "id"
    NAME = "name"
    DATE = "date"
    SCORE = "score"
    BUDGET = "budget"
    REVENUE = "revenue"
    LIKES = "likes"
    RATING = "rating"


class SortOrder(str, Enum):
    ASC = "asc"
    DESC = "desc"


@dataclass
class MovieFilters:
    search: Optional[str] = None
    genre: Optional[str] = None
    actor: Optional[str] = None
    country: Optional[str] = None
    language: Optional[str] = None
    status: Optional[MovieStatusEnum] = None
    year_from: Optional[int] = None
    year_to: Optional[int] = None
    min_score: Optional[float] = None
    max_score: Optional[float] = None
    sort_by: MovieSortField = MovieSortField.ID
    order: SortOrder = SortOrder.DESC

    def query_params(self) -> dict[str, str]:
        """
        Parameters that differ from the defaults, ready for a URL (used in prev/next links).
        """
        defaults = asdict(MovieFilters())
        params = {}
        for key, value in asdict(self).items():
            if value is None or value == defaults[key]:
                continue
            params[key] = value.value if isinstance(value, Enum) else str(value)
        return params

    def query_string(self) -> str:
        params = self.query_params()
        return f"&{urlencode(params)}" if params else ""


def get_movie_filters(
        search: Optional[str] = Query(
            None, min_length=1, max_length=100,
            description="Text to look for in the title, the overview or an actor's name (case-insensitive).",
        ),
        genre: Optional[str] = Query(None, max_length=255, description="Genre name, e.g. `Drama`."),
        actor: Optional[str] = Query(None, max_length=255, description="Exact actor name."),
        country: Optional[str] = Query(None, min_length=2, max_length=3, description="Country code, e.g. `US`."),
        language: Optional[str] = Query(None, max_length=255, description="Language name, e.g. `English`."),
        status_: Optional[MovieStatusEnum] = Query(None, alias="status", description="Release status."),
        year_from: Optional[int] = Query(None, ge=1888, le=2100, description="Released in this year or later."),
        year_to: Optional[int] = Query(None, ge=1888, le=2100, description="Released in this year or earlier."),
        min_score: Optional[float] = Query(None, ge=0, le=100, description="Minimal score (0–100)."),
        max_score: Optional[float] = Query(None, ge=0, le=100, description="Maximal score (0–100)."),
        sort_by: MovieSortField = Query(
            MovieSortField.ID, description="Field to sort by; `likes` and `rating` sort by popularity."
        ),
        order: SortOrder = Query(SortOrder.DESC, description="`asc` or `desc`."),
) -> MovieFilters:
    """
    Read the filter query parameters and check that ranges make sense.
    """
    if year_from is not None and year_to is not None and year_from > year_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "year_from must not be greater than year_to.")
    if min_score is not None and max_score is not None and min_score > max_score:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "min_score must not be greater than max_score.")
    cleaned_search = search.strip() if search else ""
    return MovieFilters(
        search=cleaned_search or None,
        genre=genre,
        actor=actor,
        country=country.upper() if country else None,
        language=language,
        status=status_,
        year_from=year_from,
        year_to=year_to,
        min_score=min_score,
        max_score=max_score,
        sort_by=sort_by,
        order=order,
    )


def apply_movie_filters(stmt: Select, filters: MovieFilters) -> Select:
    """
    Add WHERE conditions for every filter that is set. Sorting is applied separately.
    """
    if filters.search:
        pattern = f"%{filters.search}%"
        stmt = stmt.where(
            or_(
                MovieModel.name.ilike(pattern),
                MovieModel.overview.ilike(pattern),
                MovieModel.actors.any(ActorModel.name.ilike(pattern)),
            )
        )
    if filters.genre:
        stmt = stmt.where(MovieModel.genres.any(func.lower(GenreModel.name) == filters.genre.lower()))
    if filters.actor:
        stmt = stmt.where(MovieModel.actors.any(func.lower(ActorModel.name) == filters.actor.lower()))
    if filters.language:
        stmt = stmt.where(MovieModel.languages.any(func.lower(LanguageModel.name) == filters.language.lower()))
    if filters.country:
        stmt = stmt.where(MovieModel.country.has(CountryModel.code == filters.country))
    if filters.status:
        stmt = stmt.where(MovieModel.status == filters.status)
    if filters.year_from is not None:
        stmt = stmt.where(MovieModel.date >= datetime.date(filters.year_from, 1, 1))
    if filters.year_to is not None:
        stmt = stmt.where(MovieModel.date <= datetime.date(filters.year_to, 12, 31))
    if filters.min_score is not None:
        stmt = stmt.where(MovieModel.score >= filters.min_score)
    if filters.max_score is not None:
        stmt = stmt.where(MovieModel.score <= filters.max_score)
    return stmt


def _sort_column(sort_by: MovieSortField) -> ColumnElement:
    """
    A plain movie column, or a correlated subquery for popularity: number of likes / average rating.
    """
    if sort_by == MovieSortField.LIKES:
        return (
            select(func.count(MovieReactionModel.id))
            .where(MovieReactionModel.movie_id == MovieModel.id, MovieReactionModel.reaction == ReactionEnum.LIKE)
            .correlate(MovieModel)
            .scalar_subquery()
        )
    if sort_by == MovieSortField.RATING:
        return (
            select(func.coalesce(func.avg(MovieRatingModel.rating), 0))
            .where(MovieRatingModel.movie_id == MovieModel.id)
            .correlate(MovieModel)
            .scalar_subquery()
        )
    return getattr(MovieModel, sort_by.value)


def apply_movie_sorting(stmt: Select, filters: MovieFilters) -> Select:
    """
    Sort by the chosen field; `id` is a tie-breaker so pages never overlap.
    """
    column = _sort_column(filters.sort_by)
    ordered = column.asc() if filters.order == SortOrder.ASC else column.desc()
    if filters.sort_by == MovieSortField.ID:
        return stmt.order_by(ordered)
    return stmt.order_by(ordered, MovieModel.id.desc())
