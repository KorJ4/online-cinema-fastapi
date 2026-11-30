import datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from database import GenreModel, MovieModel, MoviesGenresModel, UserGroupEnum

MOVIES_URL = "/api/v1/theater/movies/"
GENRES_URL = "/api/v1/theater/genres/"


async def all_movies(db_session) -> list[MovieModel]:
    stmt = select(MovieModel).order_by(MovieModel.id).options(
        selectinload(MovieModel.genres),
        selectinload(MovieModel.actors),
        selectinload(MovieModel.country),
    )
    return list((await db_session.execute(stmt)).scalars().all())


async def fetch_ids(client, **params) -> list[int]:
    response = await client.get(MOVIES_URL, params={"per_page": 20, **params})
    assert response.status_code == 200, response.text
    return [movie["id"] for movie in response.json()["movies"]]


@pytest.mark.asyncio
async def test_search_by_title_is_case_insensitive(client, db_session, seed_database):
    movie = (await all_movies(db_session))[0]
    fragment = movie.name.split()[0].lower()

    ids = await fetch_ids(client, search=fragment)

    assert movie.id in ids
    for found in await all_movies(db_session):
        text = f"{found.name} {found.overview} {' '.join(a.name for a in found.actors)}".lower()
        assert (found.id in ids) == (fragment in text)


@pytest.mark.asyncio
async def test_search_by_actor_name(client, db_session, seed_database):
    # SQLite's lower() changes only ASCII letters ("Ñ" stays "Ñ"), so the test picks an ASCII-only name.
    # PostgreSQL ILIKE (production) has no such limit.
    pairs = sorted(
        (actor.name, movie.id)
        for movie in await all_movies(db_session)
        for actor in movie.actors
        if actor.name.isascii()
    )
    actor, movie_id = pairs[0]

    ids = await fetch_ids(client, search=actor.upper())

    assert movie_id in ids


@pytest.mark.asyncio
async def test_filter_by_genre_returns_exactly_movies_of_that_genre(client, db_session, seed_database):
    movies = await all_movies(db_session)
    genre = movies[0].genres[0].name
    expected = sorted((m.id for m in movies if genre in {g.name for g in m.genres}), reverse=True)

    ids = await fetch_ids(client, genre=genre.lower())

    assert ids == expected


@pytest.mark.asyncio
async def test_filter_by_year_range(client, db_session, seed_database):
    movies = await all_movies(db_session)
    years = sorted({m.date.year for m in movies})
    year_from, year_to = years[0], years[len(years) // 2]
    expected = {m.id for m in movies if year_from <= m.date.year <= year_to}

    ids = await fetch_ids(client, year_from=year_from, year_to=year_to)

    assert set(ids) == expected


@pytest.mark.asyncio
async def test_score_range_sorted_by_score_ascending(client, db_session, seed_database):
    response = await client.get(
        MOVIES_URL, params={"per_page": 20, "min_score": 60, "max_score": 80, "sort_by": "score", "order": "asc"}
    )

    assert response.status_code == 200
    movie_ids = [m["id"] for m in response.json()["movies"]]
    movies = {m.id: m for m in await all_movies(db_session)}
    scores = [movies[movie_id].score for movie_id in movie_ids]
    assert scores == sorted(scores)
    assert all(60 <= score <= 80 for score in scores)
    assert len(movie_ids) == sum(1 for m in movies.values() if 60 <= m.score <= 80)


@pytest.mark.asyncio
async def test_sort_by_name_ascending(client, db_session, seed_database):
    response = await client.get(MOVIES_URL, params={"per_page": 20, "sort_by": "name", "order": "asc"})

    names = [movie["name"] for movie in response.json()["movies"]]
    assert names == sorted(names)


@pytest.mark.asyncio
async def test_filter_by_country_code(client, db_session, seed_database):
    movies = await all_movies(db_session)
    code = movies[0].country.code
    expected = {m.id for m in movies if m.country.code == code}

    response = await client.get(MOVIES_URL, params={"per_page": 20, "country": code.lower()})

    data = response.json()
    assert data["total_items"] == len(expected)
    assert {movie["id"] for movie in data["movies"]} <= expected


@pytest.mark.asyncio
async def test_filter_by_status(client, db_session, seed_database):
    movies = await all_movies(db_session)
    status = movies[0].status
    expected = {m.id for m in movies if m.status == status}

    response = await client.get(MOVIES_URL, params={"per_page": 20, "status": status.value})

    data = response.json()
    assert data["total_items"] == len(expected)
    assert {movie["id"] for movie in data["movies"]} <= expected


@pytest.mark.asyncio
async def test_pagination_links_keep_filters(client, db_session, seed_database):
    response = await client.get(MOVIES_URL, params={"page": 2, "per_page": 2, "min_score": 1, "sort_by": "date"})

    data = response.json()
    assert data["prev_page"] == "/theater/movies/?page=1&per_page=2&min_score=1.0&sort_by=date"
    if data["next_page"]:
        assert data["next_page"].startswith("/theater/movies/?page=3&per_page=2&min_score=1.0&sort_by=date")


@pytest.mark.asyncio
async def test_default_links_stay_unchanged_without_filters(client, seed_database):
    response = await client.get(MOVIES_URL, params={"page": 2, "per_page": 5})

    assert response.json()["prev_page"] == "/theater/movies/?page=1&per_page=5"


@pytest.mark.asyncio
async def test_no_matches_returns_404(client, seed_database):
    response = await client.get(MOVIES_URL, params={"search": "zzzz-no-such-movie"})

    assert response.status_code == 404
    assert response.json() == {"detail": "No movies found."}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params, message",
    [
        ({"year_from": 2020, "year_to": 2010}, "year_from must not be greater than year_to."),
        ({"min_score": 90, "max_score": 10}, "min_score must not be greater than max_score."),
    ],
)
async def test_invalid_ranges(client, seed_database, params, message):
    response = await client.get(MOVIES_URL, params=params)

    assert response.status_code == 422
    assert response.json()["detail"] == message


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{"sort_by": "price"}, {"order": "up"}, {"min_score": 101}])
async def test_unknown_values_are_rejected(client, params):
    response = await client.get(MOVIES_URL, params=params)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_genres_with_movie_counts(client, db_session, seed_database):
    db_session.add(GenreModel(name="Aaa Empty Genre"))
    await db_session.commit()
    counts = dict(
        (await db_session.execute(
            select(GenreModel.name, func.count(MoviesGenresModel.c.movie_id))
            .outerjoin(MoviesGenresModel)
            .group_by(GenreModel.name)
        )).all()
    )

    response = await client.get(GENRES_URL)

    assert response.status_code == 200
    data = response.json()
    assert [genre["name"] for genre in data] == sorted(counts)
    assert {genre["name"]: genre["movie_count"] for genre in data} == counts
    assert data[0] == {"id": data[0]["id"], "name": "Aaa Empty Genre", "movie_count": 0}


NEW_MOVIE = {
    "name": "Moderated Movie",
    "date": str(datetime.date(2024, 1, 1)),
    "score": 70,
    "overview": "Created by a moderator.",
    "status": "Released",
    "budget": 1000,
    "revenue": 2000,
    "country": "US",
    "genres": ["Drama"],
    "actors": ["Some Actor"],
    "languages": ["English"],
}


@pytest.mark.asyncio
async def test_anonymous_cannot_manage_movies(client, seed_database):
    assert (await client.post(MOVIES_URL, json=NEW_MOVIE)).status_code == 401
    assert (await client.patch(f"{MOVIES_URL}1/", json={"score": 1})).status_code == 401
    assert (await client.delete(f"{MOVIES_URL}1/")).status_code == 401


@pytest.mark.asyncio
async def test_regular_user_cannot_manage_movies(client, seed_database, user_factory, auth_headers):
    headers = auth_headers(await user_factory(email="viewer@example.com"))

    assert (await client.post(MOVIES_URL, json=NEW_MOVIE, headers=headers)).status_code == 403
    assert (await client.patch(f"{MOVIES_URL}1/", json={"score": 1}, headers=headers)).status_code == 403
    assert (await client.delete(f"{MOVIES_URL}1/", headers=headers)).status_code == 403


@pytest.mark.asyncio
async def test_admin_can_create_movie(client, user_factory, auth_headers):
    headers = auth_headers(await user_factory(email="admin@example.com", group=UserGroupEnum.ADMIN))

    response = await client.post(MOVIES_URL, json=NEW_MOVIE, headers=headers)

    assert response.status_code == 201
    assert response.json()["name"] == "Moderated Movie"
