import pytest
from sqlalchemy import func, select

from database import CommentLikeModel, CommentModel, MovieModel, NotificationModel, UserGroupEnum

THEATER = "/api/v1/theater"
NOTIFICATIONS_URL = "/api/v1/notifications/"


@pytest.fixture
async def people(user_factory, auth_headers):
    """
    Three users: the author of a comment, someone who answers, and a moderator.
    """
    author = await user_factory(email="author@example.com")
    replier = await user_factory(email="replier@example.com")
    moderator = await user_factory(email="mod@example.com", group=UserGroupEnum.MODERATOR)
    return {
        "author": (author, auth_headers(author)),
        "replier": (replier, auth_headers(replier)),
        "moderator": (moderator, auth_headers(moderator)),
    }


async def movie_ids(db_session) -> list[int]:
    return list((await db_session.execute(select(MovieModel.id).order_by(MovieModel.id).limit(2))).scalars())


async def post_comment(client, movie_id: int, headers: dict, text: str, parent_id: int | None = None) -> dict:
    response = await client.post(
        f"{THEATER}/movies/{movie_id}/comments/", json={"text": text, "parent_id": parent_id}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_comment_tree_with_nested_replies_and_likes(client, db_session, seed_database, people):
    movie_id = (await movie_ids(db_session))[0]
    _, author = people["author"]
    _, replier = people["replier"]
    root = await post_comment(client, movie_id, author, "  First!  ")
    reply = await post_comment(client, movie_id, replier, "Answer", parent_id=root["id"])
    nested = await post_comment(client, movie_id, author, "Answer to answer", parent_id=reply["id"])
    second_root = await post_comment(client, movie_id, replier, "Another thread")
    await client.post(f"{THEATER}/comments/{root['id']}/like/", headers=replier)

    response = await client.get(f"{THEATER}/movies/{movie_id}/comments/")

    assert response.status_code == 200
    tree = response.json()
    assert [comment["id"] for comment in tree] == [root["id"], second_root["id"]]
    assert tree[0]["text"] == "First!"
    assert tree[0]["likes"] == 1
    assert tree[0]["replies"][0]["id"] == reply["id"]
    assert tree[0]["replies"][0]["replies"][0]["id"] == nested["id"]
    assert tree[1]["replies"] == []


@pytest.mark.asyncio
async def test_reply_notifies_parent_author_only(client, db_session, seed_database, people):
    movie_id = (await movie_ids(db_session))[0]
    author_user, author = people["author"]
    _, replier = people["replier"]
    root = await post_comment(client, movie_id, author, "Root")
    await post_comment(client, movie_id, author, "Self reply", parent_id=root["id"])

    reply = await post_comment(client, movie_id, replier, "Hello", parent_id=root["id"])

    response = await client.get(NOTIFICATIONS_URL, headers=author)
    data = response.json()
    assert data["unread_count"] == 1
    note = data["notifications"][0]
    assert note["type"] == "comment_reply"
    assert note["comment_id"] == reply["id"]
    assert note["movie_id"] == movie_id
    assert note["message"].startswith("Someone replied to your comment on '")
    replier_notes = await client.get(NOTIFICATIONS_URL, headers=replier)
    assert replier_notes.json() == {"unread_count": 0, "notifications": []}
    owner_id = await db_session.scalar(select(NotificationModel.user_id).where(NotificationModel.id == note["id"]))
    assert owner_id == author_user.id


@pytest.mark.asyncio
async def test_reply_must_belong_to_the_same_movie(client, db_session, seed_database, people):
    first, second = await movie_ids(db_session)
    _, author = people["author"]
    root = await post_comment(client, first, author, "Root")

    response = await client.post(
        f"{THEATER}/movies/{second}/comments/", json={"text": "Wrong place", "parent_id": root["id"]}, headers=author
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "The parent comment belongs to another movie."


@pytest.mark.asyncio
async def test_reply_to_missing_comment(client, db_session, seed_database, people):
    movie_id = (await movie_ids(db_session))[0]
    _, author = people["author"]

    response = await client.post(
        f"{THEATER}/movies/{movie_id}/comments/", json={"text": "Hi", "parent_id": 999}, headers=author
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Comment not found."


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["", "   ", "x" * 2001])
async def test_comment_text_validation(client, db_session, seed_database, people, text):
    movie_id = (await movie_ids(db_session))[0]
    _, author = people["author"]

    response = await client.post(f"{THEATER}/movies/{movie_id}/comments/", json={"text": text}, headers=author)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_comments_need_token_and_existing_movie(client, people):
    _, author = people["author"]

    assert (await client.post(f"{THEATER}/movies/1/comments/", json={"text": "Hi"})).status_code == 401
    assert (await client.get(f"{THEATER}/movies/999/comments/")).status_code == 404
    missing = await client.post(f"{THEATER}/movies/999/comments/", json={"text": "Hi"}, headers=author)
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_like_and_unlike_comment(client, db_session, seed_database, people):
    movie_id = (await movie_ids(db_session))[0]
    _, author = people["author"]
    _, replier = people["replier"]
    root = await post_comment(client, movie_id, author, "Like me")
    like_url = f"{THEATER}/comments/{root['id']}/like/"

    first = await client.post(like_url, headers=replier)
    second = await client.post(like_url, headers=replier)
    own = await client.post(like_url, headers=author)

    assert first.status_code == 201 and first.json() == {"comment_id": root["id"], "likes": 1}
    assert second.status_code == 409
    assert own.json()["likes"] == 2
    notes = (await client.get(NOTIFICATIONS_URL, headers=author)).json()["notifications"]
    assert [note["type"] for note in notes] == ["comment_like"]

    removed = await client.delete(like_url, headers=replier)
    assert removed.json() == {"comment_id": root["id"], "likes": 1}
    assert (await client.delete(like_url, headers=replier)).status_code == 404
    assert (await client.post(f"{THEATER}/comments/999/like/", headers=replier)).status_code == 404


@pytest.mark.asyncio
async def test_delete_comment_permissions_and_cascade(client, db_session, seed_database, people):
    movie_id = (await movie_ids(db_session))[0]
    _, author = people["author"]
    _, replier = people["replier"]
    _, moderator = people["moderator"]
    root = await post_comment(client, movie_id, author, "Root")
    reply = await post_comment(client, movie_id, replier, "Reply", parent_id=root["id"])
    await post_comment(client, movie_id, author, "Nested", parent_id=reply["id"])
    await client.post(f"{THEATER}/comments/{reply['id']}/like/", headers=author)
    other = await post_comment(client, movie_id, replier, "Other thread")

    forbidden = await client.delete(f"{THEATER}/comments/{root['id']}/", headers=replier)
    assert forbidden.status_code == 403

    deleted = await client.delete(f"{THEATER}/comments/{root['id']}/", headers=author)
    assert deleted.status_code == 204
    db_session.expire_all()
    remaining = list((await db_session.execute(select(CommentModel.id))).scalars())
    assert remaining == [other["id"]]
    assert await db_session.scalar(select(func.count(CommentLikeModel.id))) == 0
    assert await db_session.scalar(select(func.count(NotificationModel.id))) == 0

    by_moderator = await client.delete(f"{THEATER}/comments/{other['id']}/", headers=moderator)
    assert by_moderator.status_code == 204
    assert (await client.delete(f"{THEATER}/comments/{other['id']}/", headers=moderator)).status_code == 404


@pytest.mark.asyncio
async def test_mark_notifications_read(client, db_session, seed_database, people):
    movie_id = (await movie_ids(db_session))[0]
    _, author = people["author"]
    _, replier = people["replier"]
    root = await post_comment(client, movie_id, author, "Root")
    for text in ("one", "two", "three"):
        await post_comment(client, movie_id, replier, text, parent_id=root["id"])
    notes = (await client.get(NOTIFICATIONS_URL, headers=author)).json()["notifications"]

    single = await client.post(f"{NOTIFICATIONS_URL}{notes[0]['id']}/read/", headers=author)
    assert single.status_code == 200 and single.json()["is_read"] is True
    unread = (await client.get(NOTIFICATIONS_URL, params={"unread_only": True}, headers=author)).json()
    assert unread["unread_count"] == 2 and len(unread["notifications"]) == 2

    foreign = await client.post(f"{NOTIFICATIONS_URL}{notes[1]['id']}/read/", headers=replier)
    assert foreign.status_code == 404

    everything = await client.post(f"{NOTIFICATIONS_URL}read-all/", headers=author)
    assert everything.json() == {"message": "Marked 2 notification(s) as read."}
    assert (await client.get(NOTIFICATIONS_URL, headers=author)).json()["unread_count"] == 0


@pytest.mark.asyncio
async def test_notifications_need_token(client):
    assert (await client.get(NOTIFICATIONS_URL)).status_code == 401
    assert (await client.post(f"{NOTIFICATIONS_URL}read-all/")).status_code == 401
