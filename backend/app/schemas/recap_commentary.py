"""Request/response models for commissioner weekly recap commentary."""

from typing import Any

from pydantic import BaseModel, Field

COMMENTARY_MAX_LENGTH = 1000


class RecapCommentaryEntry(BaseModel):
    author_profile_id: int
    author_name: str
    text: str
    created_at: str | None = None
    updated_at: str | None = None
    mine: bool = False


class RecapCommentaryPreview(BaseModel):
    week_start: str
    week_end: str
    highlights: dict[str, Any] | None = None
    commentary: list[RecapCommentaryEntry]
    locked: bool
    own_text: str | None = None
    caller_profile_id: int | None = None
    is_admin: bool = False


class RecapCommentarySave(BaseModel):
    text: str = Field(..., max_length=COMMENTARY_MAX_LENGTH)
    author_profile_id: int | None = None


class RecapCommentarySaved(BaseModel):
    week_start: str
    author_profile_id: int
    text: str
    created_at: str | None = None
    updated_at: str | None = None
