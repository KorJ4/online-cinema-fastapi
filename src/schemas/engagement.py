from typing import Optional

from pydantic import BaseModel, Field

from database.models.engagement import ReactionEnum


class ReactionRequestSchema(BaseModel):
    reaction: ReactionEnum

    model_config = {"json_schema_extra": {"examples": [{"reaction": "like"}]}}


class RatingRequestSchema(BaseModel):
    rating: int = Field(..., ge=1, le=10, description="Whole number from 1 to 10.")

    model_config = {"json_schema_extra": {"examples": [{"rating": 8}]}}


class MovieStatsSchema(BaseModel):
    movie_id: int
    likes: int
    dislikes: int
    average_rating: Optional[float] = Field(None, description="Mean of all ratings, `null` when nobody rated.")
    ratings_count: int
    my_reaction: Optional[ReactionEnum] = Field(None, description="Only filled when an access token is sent.")
    my_rating: Optional[int] = Field(None, description="Only filled when an access token is sent.")

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "movie_id": 1,
                    "likes": 12,
                    "dislikes": 3,
                    "average_rating": 7.5,
                    "ratings_count": 10,
                    "my_reaction": "like",
                    "my_rating": 8,
                }
            ]
        }
    }
