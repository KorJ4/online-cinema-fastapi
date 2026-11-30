# Online Cinema API

Backend for an online cinema: people register, browse a movie catalog, react to and discuss movies,
keep favorites, put movies into a cart and buy them with Stripe.

- 37 REST endpoints documented in Swagger, JWT auth with `user` / `moderator` / `admin` roles
- 8 features added in separate pull requests, each with its own tests and Alembic migration
- 208 automated tests (integration, unit and e2e), about 90% line coverage reported in CI
Built with **FastAPI**, **SQLAlchemy 2 (async)**, **PostgreSQL**, **Alembic**, **Celery + Redis**,
**MinIO (S3)**, **MongoDB** and **Docker**.

The project grew out of the Mate academy "Online Cinema" homework series (parts 1–5).
Every feature below was added in its own branch and pull request.

## Contents

- [Features](#features)
- [Tech stack](#tech-stack)
- [Run locally with Docker](#run-locally-with-docker)
- [Run tests and coverage](#run-tests-and-coverage)
- [API documentation and authorization](#api-documentation-and-authorization)
- [Project structure](#project-structure)
- [Deployment](#deployment)

## Features

### Base (from parts 1–5)

| Area | What it does |
|------|--------------|
| Accounts | Register with email + password, activate the account by a token sent by email, log in (JWT access + refresh tokens), refresh the access token, reset a forgotten password. |
| User groups | Every user belongs to `user`, `moderator` or `admin`. |
| Profiles | First/last name, gender, date of birth, info and an avatar uploaded to MinIO (S3). |
| Movies | Paginated list, details, create/update/delete with genres, actors, languages and country. |
| Activity | Real-time user activity stream over WebSockets, stored in MongoDB. |

### Added in this project

| # | Feature | Pull request |
|---|---------|--------------|
| 0 | Shared `get_current_user` dependency, role checks, `GET /accounts/me/`, coverage in CI | [#1](https://github.com/KorJ4/online-cinema-fastapi/pull/1) |
| 1 | Logout (refresh token revocation), logout from all devices, resend activation link | [#2](https://github.com/KorJ4/online-cinema-fastapi/pull/2) |
| 2 | Celery beat task that deletes expired activation / password reset / refresh tokens | [#3](https://github.com/KorJ4/online-cinema-fastapi/pull/3) |
| 3 | Catalog search, filters, sorting, genres with movie counts, moderator-only movie management | [#4](https://github.com/KorJ4/online-cinema-fastapi/pull/4) |
| 4 | Likes / dislikes, 1–10 ratings, movie stats, sorting by popularity | [#5](https://github.com/KorJ4/online-cinema-fastapi/pull/5) |
| 5 | Comment threads with replies, comment likes, notifications | [#6](https://github.com/KorJ4/online-cinema-fastapi/pull/6) |
| 6 | Favorites with the same search, filters and sorting as the catalog | [#7](https://github.com/KorJ4/online-cinema-fastapi/pull/7) |
| 7 | Movie prices and the shopping cart | [#8](https://github.com/KorJ4/online-cinema-fastapi/pull/8) |
| 8 | Orders, Stripe Checkout payments with a signed webhook, payment history | [#9](https://github.com/KorJ4/online-cinema-fastapi/pull/9) |

The feature list is updated by every pull request.

### 1. Logout and activation resend

| Method | Endpoint | Auth | What it does |
|--------|----------|------|--------------|
| POST | `/api/v1/accounts/logout/` | — | Body `{"refresh_token": "..."}`. Deletes this refresh token, so `/refresh/` stops working for the session. |
| POST | `/api/v1/accounts/logout-all/` | user | Deletes every refresh token of the current user ("log out everywhere"). |
| POST | `/api/v1/accounts/activate/resend/` | — | Body `{"email": "..."}`. Gives an inactive account a new 24-hour token and emails the link. Always answers the same message, so it does not reveal which emails are registered. |
| GET | `/api/v1/accounts/me/` | user | Shows the current user and group. |

Activation emails now contain a link with both `email` and `token` in the query string.
Every JWT carries a random `jti`, so two logins in the same second no longer collide on the unique refresh token.

### 2. Periodic cleanup of expired tokens (Celery beat)

- `src/tasks/celery_app.py` — the Celery app (broker and results in Redis) and the beat schedule.
- `src/tasks/tokens.py` — `delete_expired_tokens_task` removes every activation, password reset and refresh
  token whose `expires_at` has passed and returns how many rows it deleted per table.
- The Docker stacks run three extra containers: `redis`, `celery_worker` and `celery_beat`.
  Beat only puts the task into Redis on schedule; the worker executes it.

| Variable | Default | Meaning |
|----------|---------|---------|
| `CELERY_BROKER_URL` | `redis://redis:6379/0` | Where beat sends tasks |
| `CELERY_RESULT_BACKEND` | `redis://redis:6379/1` | Where task results are stored |
| `TOKEN_CLEANUP_INTERVAL_MINUTES` | `60` | How often the cleanup runs |

Run it by hand: `docker compose -f docker-compose-dev.yml exec celery_worker celery -A tasks.celery_app call tasks.tokens.delete_expired_tokens_task`.

### 3. Catalog search, filters and sorting

`GET /api/v1/theater/movies/` accepts these optional query parameters (they can be combined):

| Parameter | Example | Meaning |
|-----------|---------|---------|
| `search` | `war` | Case-insensitive text in the title, the overview or an actor's name |
| `genre` | `Drama` | Movies that have this genre |
| `actor` | `Tom Hanks` | Movies with this actor |
| `country` | `US` | Country code |
| `language` | `English` | Spoken language |
| `status` | `Released` | `Released`, `Post Production`, `In Production` |
| `year_from`, `year_to` | `2000`, `2010` | Release year range |
| `min_score`, `max_score` | `70`, `100` | Score range (0–100) |
| `sort_by` | `score` | `id` (default), `name`, `date`, `score`, `budget`, `revenue` |
| `order` | `asc` | `desc` (default) or `asc` |

Example: `/api/v1/theater/movies/?search=war&genre=Drama&year_from=2000&sort_by=score&order=desc`.
`prev_page` and `next_page` keep the filters. Wrong ranges (`year_from > year_to`) answer `422`.

| Method | Endpoint | Auth | What it does |
|--------|----------|------|--------------|
| GET | `/api/v1/theater/genres/` | — | Every genre with `movie_count`, sorted by name |
| POST / PATCH / DELETE | `/api/v1/theater/movies/...` | moderator, admin | Create, update, delete movies (regular users get `403`) |

### 4. Likes, dislikes and ratings

| Method | Endpoint | Auth | What it does |
|--------|----------|------|--------------|
| PUT | `/api/v1/theater/movies/{id}/reaction/` | user | Body `{"reaction": "like"}` or `"dislike"`. One reaction per user; a new one replaces the old. |
| DELETE | `/api/v1/theater/movies/{id}/reaction/` | user | Remove my reaction |
| PUT | `/api/v1/theater/movies/{id}/rating/` | user | Body `{"rating": 8}` — whole number 1–10, one rating per user |
| DELETE | `/api/v1/theater/movies/{id}/rating/` | user | Remove my rating |
| GET | `/api/v1/theater/movies/{id}/stats/` | optional | `likes`, `dislikes`, `average_rating`, `ratings_count`; with a token also `my_reaction`, `my_rating` |

The catalog can be sorted by popularity: `?sort_by=likes` or `?sort_by=rating`.

### 5. Comments and notifications

| Method | Endpoint | Auth | What it does |
|--------|----------|------|--------------|
| GET | `/api/v1/theater/movies/{id}/comments/` | — | Threads: top-level comments with `likes` and nested `replies` |
| POST | `/api/v1/theater/movies/{id}/comments/` | user | `{"text": "..."}` or `{"text": "...", "parent_id": 5}` to reply |
| DELETE | `/api/v1/theater/comments/{id}/` | author, moderator, admin | Deletes the comment with all its replies |
| POST / DELETE | `/api/v1/theater/comments/{id}/like/` | user | Like / unlike a comment |
| GET | `/api/v1/notifications/?unread_only=true` | user | My notifications and `unread_count` |
| POST | `/api/v1/notifications/{id}/read/` | user | Mark one as read |
| POST | `/api/v1/notifications/read-all/` | user | Mark all as read |

A reply creates a `comment_reply` notification and a like creates a `comment_like` notification
for the comment's author (nobody is notified about their own actions).

### 6. Favorites

| Method | Endpoint | Auth | What it does |
|--------|----------|------|--------------|
| POST | `/api/v1/theater/movies/{id}/favorite/` | user | Add to favorites (`409` if already there) |
| DELETE | `/api/v1/theater/movies/{id}/favorite/` | user | Remove from favorites |
| GET | `/api/v1/theater/favorites/` | user | My favorites, paginated; accepts every catalog parameter (`search`, `genre`, `sort_by`, ...) |

### 7. Shopping cart

Every movie has a `price` (USD, `9.99` by default, set by moderators). Money is returned as a string
(`"9.99"`) so no cents are lost to floating point.

| Method | Endpoint | Auth | What it does |
|--------|----------|------|--------------|
| GET | `/api/v1/cart/` | user | My cart: items with current prices, `total_items`, `total_price` |
| POST | `/api/v1/cart/items/` | user | `{"movie_id": 1}` — add a movie (`409` if it is already there) |
| DELETE | `/api/v1/cart/items/{movie_id}/` | user | Remove one movie |
| DELETE | `/api/v1/cart/` | user | Empty the cart |
| GET | `/api/v1/cart/users/{user_id}/` | admin | Look into a user's cart |

A movie the user has already bought cannot be added to the cart again (`409`).

### 8. Orders and Stripe payments

```
cart ──POST /orders/──▶ order (pending) ──POST /orders/{id}/checkout/──▶ Stripe Checkout page
                                                                              │ user pays
order (paid) + payment ◀──POST /payments/webhook/ (signed by Stripe)──────────┘
```

| Method | Endpoint | Auth | What it does |
|--------|----------|------|--------------|
| POST | `/api/v1/orders/` | user | Turn the cart into a `pending` order; prices are fixed at this moment. Movies already bought or waiting in another pending order are skipped (`skipped_movie_ids`) |
| GET | `/api/v1/orders/` | user | My orders, newest first |
| GET | `/api/v1/orders/{id}/` | owner, admin | One order |
| POST | `/api/v1/orders/{id}/cancel/` | owner | Cancel a `pending` order |
| POST | `/api/v1/orders/{id}/checkout/` | owner | Create a Stripe Checkout session, returns `checkout_url` |
| GET | `/api/v1/orders/purchased-movies/` | user | Movies I own, with catalog filters |
| GET | `/api/v1/orders/admin/` | admin | All orders, filters `user_id`, `status`, `date_from`, `date_to` |
| POST | `/api/v1/payments/webhook/` | Stripe signature | `checkout.session.completed` → order `paid` + payment record (idempotent) |
| GET | `/api/v1/payments/` | user | My payment history |

Safety rules:
- the webhook checks the `Stripe-Signature` header (HMAC-SHA256, max. 5 minutes old), the paid amount and the order
  status, so a repeated or forged event cannot mark an order paid twice;
- card data never reaches this API — people pay on the Stripe-hosted page;
- a movie that was ordered cannot be deleted from the catalog (`409`, plus `ON DELETE RESTRICT` in the database).

**Try it with Stripe test mode**

1. Create a free Stripe account and copy the test secret key (`sk_test_...`) into `STRIPE_SECRET_KEY` in `.env`.
2. Install the [Stripe CLI](https://docs.stripe.com/stripe-cli) and run
   `stripe listen --forward-to localhost:8000/api/v1/payments/webhook/`; put the printed `whsec_...` into
   `STRIPE_WEBHOOK_SECRET` and restart the stack.
3. Add movies to the cart, `POST /orders/`, `POST /orders/{id}/checkout/`, open `checkout_url`
   and pay with card `4242 4242 4242 4242`, any future date and any CVC.
4. `GET /orders/{id}/` shows `paid`, `GET /payments/` shows the payment.

Without keys the API still works; checkout answers `503 Payments are not configured.`
Tests never call Stripe: the API tests use `FakePaymentService`, and the Stripe service itself is tested
offline with signatures built exactly like Stripe builds them.

## Tech stack

| Layer | Tools |
|-------|-------|
| Web framework | FastAPI, Pydantic v2, Uvicorn / Gunicorn |
| Database | PostgreSQL 17 (SQLite in memory for tests), SQLAlchemy 2 async, Alembic |
| Auth | JWT (python-jose), bcrypt password hashes |
| Storage | MinIO (S3 API) for avatars, MongoDB for activity |
| Email | aiosmtplib + Jinja2 templates, MailHog in development |
| Background jobs | Celery 5 + Redis 7, celery beat |
| Payments | Stripe Checkout + signed webhooks |
| Quality | pytest, pytest-asyncio, pytest-cov, flake8, GitHub Actions |
| Infrastructure | Docker Compose (dev, tests, prod with nginx) |

## Run locally with Docker

```bash
git clone https://github.com/KorJ4/online-cinema-fastapi.git
cd online-cinema-fastapi
cp .env.sample .env            # adjust passwords if you like
docker compose -f docker-compose-dev.yml up --build
```

| Service | URL |
|---------|-----|
| API + Swagger | http://localhost:8000/docs |
| ReDoc | http://localhost:8000/redoc |
| MailHog (read activation emails) | http://localhost:8025 |
| pgAdmin | http://localhost:3333 |
| MinIO console | http://localhost:9001 |

The `migrator` container applies Alembic migrations and seeds movies from
`src/database/seed_data/imdb_movies.csv` on the first start.

## Run tests and coverage

Tests use an in-memory SQLite database, so no Docker is needed for them.

```bash
poetry install
poetry run flake8 src
poetry run pytest src/tests/test_integration src/tests/test_unit --cov --cov-report=term-missing
poetry run pytest src/tests/test_integration src/tests/test_unit --cov --cov-report=html   # open htmlcov/index.html
```

End-to-end tests (real MailHog, MinIO and MongoDB) run in Docker:

```bash
docker compose -f docker-compose-tests.yml up --build --abort-on-container-exit --exit-code-from web
```

GitHub Actions runs flake8, all tests with coverage (the table is on the job summary page,
the HTML report is attached as the `coverage-report` artifact) and the e2e suite for every pull request.

## API documentation and authorization

Interactive docs live at `/docs` (Swagger UI) and `/redoc`. Every endpoint has a summary,
a description, request/response schemas and the possible error codes.

To call endpoints with a lock icon:

1. `POST /api/v1/accounts/register/` — create an account.
2. Open MailHog, copy the activation token and call `POST /api/v1/accounts/activate/`.
3. `POST /api/v1/accounts/login/` — copy `access_token` from the response.
4. Press **Authorize** in Swagger and paste the token. `GET /api/v1/accounts/me/` shows who you are.

Moderator and admin endpoints check the user group and answer `403` to regular users.

## Project structure

```
src/
├── config/          settings and dependency providers
├── database/        SQLAlchemy models, sessions, Alembic migrations, seed data
├── routes/          FastAPI routers (one file per area)
├── schemas/         Pydantic request/response models
├── security/        JWT manager, password hashing, current-user and role dependencies
├── notifications/   email sender and templates
├── payments/        payment service interface and the Stripe implementation
├── tasks/           Celery app and periodic tasks
├── storages/        S3 (MinIO) client
├── user_activity/   WebSocket activity tracking
└── tests/           integration, unit and e2e tests with fakes and stubs
```

## Deployment

`docker-compose-prod.yml` runs the stack behind nginx with Basic Auth on the docs.
The step-by-step AWS EC2 guide is in [docs/deploy_aws_ec2.md](docs/deploy_aws_ec2.md).
