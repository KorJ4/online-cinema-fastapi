from fastapi import FastAPI

from routes import (
    movie_router,
    accounts_router,
    profiles_router,
    users_activity_router,
    engagement_router,
    comments_router,
    notifications_router,
    cart_router,
    orders_router,
    payments_router
)
from lifespan import lifespan

API_DESCRIPTION = """
Online cinema backend: user accounts, a movie catalog, reactions and comments, a cart, orders and Stripe payments.

**How to try protected endpoints in Swagger**

1. `POST /api/v1/accounts/register/` and activate the account with the token from the email
   (MailHog in the dev stack).
2. `POST /api/v1/accounts/login/` and copy `access_token`.
3. Click **Authorize** (top right), paste the token and press *Authorize*.

Endpoints marked with a lock need that token.
"""

OPENAPI_TAGS = [
    {"name": "accounts", "description": "Registration, activation, login, token refresh and logout."},
    {"name": "profiles", "description": "User profiles with avatars stored in S3 (MinIO)."},
    {"name": "theater", "description": "Movie catalog: search, filters, sorting, genres; moderators manage movies."},
    {"name": "engagement", "description": "Likes, dislikes and 1–10 ratings of movies."},
    {"name": "comments", "description": "Comment threads on movies and likes of comments."},
    {"name": "notifications", "description": "Notifications about replies to and likes of your comments."},
    {"name": "cart", "description": "Shopping cart: add, remove and review movies before ordering."},
    {"name": "orders", "description": "Orders from the cart, Stripe Checkout, cancellation, purchased movies."},
    {"name": "payments", "description": "Stripe webhook and payment history."},
    {"name": "activity", "description": "Real-time user activity over WebSockets."},
]

app = FastAPI(
    title="Online Cinema API",
    description=API_DESCRIPTION,
    version="1.0.0",
    openapi_tags=OPENAPI_TAGS,
    lifespan=lifespan
)

api_version_prefix = "/api/v1"

app.include_router(accounts_router, prefix=f"{api_version_prefix}/accounts", tags=["accounts"])
app.include_router(profiles_router, prefix=f"{api_version_prefix}/profiles", tags=["profiles"])
app.include_router(movie_router, prefix=f"{api_version_prefix}/theater", tags=["theater"])
app.include_router(engagement_router, prefix=f"{api_version_prefix}/theater", tags=["engagement"])
app.include_router(comments_router, prefix=f"{api_version_prefix}/theater", tags=["comments"])
app.include_router(notifications_router, prefix=f"{api_version_prefix}/notifications", tags=["notifications"])
app.include_router(cart_router, prefix=f"{api_version_prefix}/cart", tags=["cart"])
app.include_router(orders_router, prefix=f"{api_version_prefix}/orders", tags=["orders"])
app.include_router(payments_router, prefix=f"{api_version_prefix}/payments", tags=["payments"])
app.include_router(users_activity_router, prefix=f"{api_version_prefix}/activity", tags=["activity"])
