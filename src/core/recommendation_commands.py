"""Frozen, bounded requests for "if you liked this, try that" book recommendations."""

from __future__ import annotations

import uuid
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Operation = Literal["recommend", "remove"]
COMMAND_FIELDS: dict[str, set[str]] = {
    "recommend": {"book_id", "title", "author", "url", "reason"},
    "remove": {"recommendation_id"},
}
_REQUIRED: dict[str, set[str]] = {
    "recommend": {"book_id", "title", "author"},
    "remove": {"recommendation_id"},
}


class RecommendationCommand(BaseModel):
    """Recommend a book to readers of a club book, or remove a recommendation.

    The recommended book is described by title and author (and an optional URL); it never
    joins the club's library, polls or reading history.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    operation: Operation = Field(description="Requested recommendation operation.")
    book_id: uuid.UUID | None = Field(
        default=None, description="Club book the recommendation is for; the club must have read it."
    )
    recommendation_id: uuid.UUID | None = Field(default=None, description="Existing recommendation in the club.")
    title: str | None = Field(default=None, min_length=1, max_length=500, description="Recommended book's title.")
    author: str | None = Field(default=None, min_length=1, max_length=255, description="Recommended book's author.")
    url: str = Field(default="", max_length=500, description="Optional link for the recommended book.")
    reason: str = Field(default="", max_length=200, description="Optional one-line reason; blank allowed.")

    @model_validator(mode="after")
    def _fields_match_operation(self) -> Self:
        allowed = COMMAND_FIELDS[self.operation] | {"operation"}
        extra = sorted(self.model_fields_set - allowed)
        if extra:
            message = f"{self.operation} does not take: {', '.join(extra)}."
            raise ValueError(message)
        missing = sorted(name for name in _REQUIRED[self.operation] if getattr(self, name) is None)
        if missing:
            message = f"{self.operation} requires: {', '.join(missing)}."
            raise ValueError(message)
        return self
