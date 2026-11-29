import pytest
from sqlalchemy import func, select

from database import MovieModel, MovieRatingModel, MovieReactionModel

MOVIES_URL = "/api/v1/theater/movies/"


def url(movie_id: int, action: str) -> str:
    return f"{MOVIES_URL}{movie_id}/{action}/"


async def first_movie_ids(db_session, count: int = 3) -> list[int]:
    return list((await db_session.execute(select(MovieModel.id).order_by(MovieModel.id).limit(count))).scalars())


@pytest.fixture
async def viewers(user_factory, auth_headers):
    users = [await user_factory(email=f"viewer{i}@example.com") for i in range(3)]
    return [auth_headers(user) for user in users]


@pytest.mark.asyncio
async def test_stats_of_untouched_movie(client, db_session, seed_database):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    response = await client.get(url(movie_id, "stats"))

    assert response.status_code == 200
    assert response.json() == {
        "movie_id": movie_id,
        "likes": 0,
        "dislikes": 0,
        "average_rating": None,
        "ratings_count": 0,
        "my_reaction": None,
        "my_rating": None,
    }


@pytest.mark.asyncio
async def test_like_dislike_and_counters(client, db_session, seed_database, viewers):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    await client.put(url(movie_id, "reaction"), json={"reaction": "like"}, headers=viewers[0])
    await client.put(url(movie_id, "reaction"), json={"reaction": "like"}, headers=viewers[1])
    response = await client.put(url(movie_id, "reaction"), json={"reaction": "dislike"}, headers=viewers[2])

    assert response.status_code == 200
    data = response.json()
    assert (data["likes"], data["dislikes"], data["my_reaction"]) == (2, 1, "dislike")


@pytest.mark.asyncio
async def test_second_reaction_replaces_first(client, db_session, seed_database, viewers):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    await client.put(url(movie_id, "reaction"), json={"reaction": "like"}, headers=viewers[0])
    response = await client.put(url(movie_id, "reaction"), json={"reaction": "dislike"}, headers=viewers[0])

    assert (response.json()["likes"], response.json()["dislikes"]) == (0, 1)
    rows = await db_session.scalar(select(func.count(MovieReactionModel.id)))
    assert rows == 1


@pytest.mark.asyncio
async def test_remove_reaction(client, db_session, seed_database, viewers):
    movie_id = (await first_movie_ids(db_session, 1))[0]
    await client.put(url(movie_id, "reaction"), json={"reaction": "like"}, headers=viewers[0])

    response = await client.delete(url(movie_id, "reaction"), headers=viewers[0])

    assert response.status_code == 204
    again = await client.delete(url(movie_id, "reaction"), headers=viewers[0])
    assert again.status_code == 404
    assert again.json()["detail"] == "You have no reaction on this movie."


@pytest.mark.asyncio
async def test_ratings_average_and_replacement(client, db_session, seed_database, viewers):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    await client.put(url(movie_id, "rating"), json={"rating": 10}, headers=viewers[0])
    await client.put(url(movie_id, "rating"), json={"rating": 5}, headers=viewers[1])
    await client.put(url(movie_id, "rating"), json={"rating": 6}, headers=viewers[1])
    response = await client.get(url(movie_id, "stats"), headers=viewers[1])

    data = response.json()
    assert data["ratings_count"] == 2
    assert data["average_rating"] == 8.0
    assert data["my_rating"] == 6
    assert data["my_reaction"] is None


@pytest.mark.asyncio
async def test_remove_rating(client, db_session, seed_database, viewers):
    movie_id = (await first_movie_ids(db_session, 1))[0]
    await client.put(url(movie_id, "rating"), json={"rating": 7}, headers=viewers[0])

    assert (await client.delete(url(movie_id, "rating"), headers=viewers[0])).status_code == 204
    assert await db_session.scalar(select(func.count(MovieRatingModel.id))) == 0
    missing = await client.delete(url(movie_id, "rating"), headers=viewers[0])
    assert missing.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("rating", [0, 11, 7.5, "good"])
async def test_rating_must_be_whole_number_from_1_to_10(client, db_session, seed_database, viewers, rating):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    response = await client.put(url(movie_id, "rating"), json={"rating": rating}, headers=viewers[0])

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_unknown_reaction_value(client, db_session, seed_database, viewers):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    response = await client.put(url(movie_id, "reaction"), json={"reaction": "love"}, headers=viewers[0])

    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("action, body", [("reaction", {"reaction": "like"}), ("rating", {"rating": 5})])
async def test_anonymous_cannot_react_or_rate(client, db_session, seed_database, action, body):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    assert (await client.put(url(movie_id, action), json=body)).status_code == 401
    assert (await client.delete(url(movie_id, action))).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, action, body",
    [("put", "reaction", {"reaction": "like"}), ("put", "rating", {"rating": 5}), ("get", "stats", None)],
)
async def test_unknown_movie_returns_404(client, viewers, method, action, body):
    kwargs = {"headers": viewers[0]}
    if body:
        kwargs["json"] = body

    response = await getattr(client, method)(url(99999, action), **kwargs)

    assert response.status_code == 404
    assert response.json()["detail"] == "Movie with the given ID was not found."


@pytest.mark.asyncio
async def test_stats_rejects_invalid_token(client, db_session, seed_database):
    movie_id = (await first_movie_ids(db_session, 1))[0]

    response = await client.get(url(movie_id, "stats"), headers={"Authorization": "Bearer broken"})

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_catalog_sorted_by_likes_and_rating(client, db_session, seed_database, viewers):
    first, second, third = await first_movie_ids(db_session, 3)
    for headers in viewers:
        await client.put(url(second, "reaction"), json={"reaction": "like"}, headers=headers)
    await client.put(url(third, "reaction"), json={"reaction": "like"}, headers=viewers[0])
    await client.put(url(first, "reaction"), json={"reaction": "dislike"}, headers=viewers[1])
    await client.put(url(third, "rating"), json={"rating": 9}, headers=viewers[0])
    await client.put(url(first, "rating"), json={"rating": 4}, headers=viewers[0])

    by_likes = await client.get(MOVIES_URL, params={"sort_by": "likes", "order": "desc", "per_page": 2})
    by_rating = await client.get(MOVIES_URL, params={"sort_by": "rating", "order": "desc", "per_page": 2})

    assert [movie["id"] for movie in by_likes.json()["movies"]] == [second, third]
    assert [movie["id"] for movie in by_rating.json()["movies"]] == [third, first]
