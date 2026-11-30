from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator

from database.models.comments import NotificationTypeEnum


class CommentCreateSchema(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    parent_id: Optional[int] = Field(None, description="ID of the comment you answer; leave empty for a new thread.")

    @field_validator("text")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Comment text must not be empty.")
        return value

    model_config = {"json_schema_extra": {"examples": [{"text": "Great ending!", "parent_id": None}]}}


class CommentSchema(BaseModel):
    id: int
    movie_id: int
    author_id: int
    parent_id: Optional[int]
    text: str
    created_at: datetime
    likes: int = 0
    replies: list["CommentSchema"] = Field(default_factory=list)


class CommentLikeResponseSchema(BaseModel):
    comment_id: int
    likes: int


class NotificationSchema(BaseModel):
    id: int
    type: NotificationTypeEnum
    message: str
    movie_id: Optional[int]
    comment_id: Optional[int]
    is_read: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class NotificationListSchema(BaseModel):
    unread_count: int
    notifications: list[NotificationSchema]
