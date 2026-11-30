import pytest
from sqlalchemy import select

from database import FavoriteMovieModel, MovieModel

THEATER = "/api/v1/theater"
FAVORITES_URL = f"{THEATER}/favorites/"


async def movies(db_session, count: int = 3) -> list[MovieModel]:
    stmt = select(MovieModel).order_by(MovieModel.id).limit(count)
    return list((await db_session.execute(stmt)).scalars())


@pytest.fixture
async def viewer(user_factory, auth_headers):
    return auth_headers(await user_factory(email="fan@example.com"))


@pytest.mark.asyncio
async def test_empty_favorites_is_not_an_error(client, viewer):
    response = await client.get(FAVORITES_URL, headers=viewer)

    assert response.status_code == 200
    assert response.json() == {
        "movies": [], "prev_page": None, "next_page": None, "total_pages": 0, "total_items": 0
    }


@pytest.mark.asyncio
async def test_add_list_and_remove_favorites(client, db_session, seed_database, viewer):
    first, second, third = await movies(db_session)
    for movie in (first, third):
        response = await client.post(f"{THEATER}/movies/{movie.id}/favorite/", headers=viewer)
        assert response.status_code == 201
        assert response.json() == {"message": "Movie added to favorites."}

    listed = await client.get(FAVORITES_URL, headers=viewer)
    assert [m["id"] for m in listed.json()["movies"]] == [third.id, first.id]
    assert listed.json()["total_items"] == 2

    removed = await client.delete(f"{THEATER}/movies/{first.id}/favorite/", headers=viewer)
    assert removed.status_code == 204
    after = await client.get(FAVORITES_URL, headers=viewer)
    assert [m["id"] for m in after.json()["movies"]] == [third.id]
    assert second.id not in [m["id"] for m in after.json()["movies"]]


@pytest.mark.asyncio
async def test_favorite_twice_and_remove_missing(client, db_session, seed_database, viewer):
    movie = (await movies(db_session, 1))[0]
    await client.post(f"{THEATER}/movies/{movie.id}/favorite/", headers=viewer)

    duplicate = await client.post(f"{THEATER}/movies/{movie.id}/favorite/", headers=viewer)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "The movie is already in your favorites."
    rows = (await db_session.execute(select(FavoriteMovieModel))).scalars().all()
    assert len(rows) == 1

    other = (await movies(db_session, 2))[1]
    missing = await client.delete(f"{THEATER}/movies/{other.id}/favorite/", headers=viewer)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_favorites_are_private(client, db_session, seed_database, viewer, user_factory, auth_headers):
    movie = (await movies(db_session, 1))[0]
    stranger = auth_headers(await user_factory(email="stranger@example.com"))
    await client.post(f"{THEATER}/movies/{movie.id}/favorite/", headers=viewer)

    response = await client.get(FAVORITES_URL, headers=stranger)

    assert response.json()["total_items"] == 0


@pytest.mark.asyncio
async def test_favorites_support_catalog_filters_and_sorting(client, db_session, seed_database, viewer):
    picked = await movies(db_session, 3)
    for movie in picked:
        await client.post(f"{THEATER}/movies/{movie.id}/favorite/", headers=viewer)
    by_name = sorted(picked, key=lambda movie: movie.name)
    word = picked[0].name.split()[0]

    sorted_response = await client.get(FAVORITES_URL, params={"sort_by": "name", "order": "asc"}, headers=viewer)
    search_response = await client.get(FAVORITES_URL, params={"search": word}, headers=viewer)
    paged = await client.get(FAVORITES_URL, params={"per_page": 1, "sort_by": "name"}, headers=viewer)

    assert [m["id"] for m in sorted_response.json()["movies"]] == [m.id for m in by_name]
    assert picked[0].id in [m["id"] for m in search_response.json()["movies"]]
    assert paged.json()["next_page"] == "/theater/favorites/?page=2&per_page=1&sort_by=name"


@pytest.mark.asyncio
async def test_favorites_need_token_and_movie(client, viewer):
    assert (await client.get(FAVORITES_URL)).status_code == 401
    assert (await client.post(f"{THEATER}/movies/1/favorite/")).status_code == 401
    assert (await client.post(f"{THEATER}/movies/999/favorite/", headers=viewer)).status_code == 404
