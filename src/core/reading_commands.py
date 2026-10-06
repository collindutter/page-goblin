"""Bounded shared inputs for catalog queries and own-member reading changes."""

import uuid
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TitleSearch(BaseModel):
    """Read-only Open Library title lookup with bounded pagination."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    query: str = Field(min_length=2, max_length=200)
    offset: int = Field(default=0, ge=0, le=10000, strict=True)
    limit: int = Field(default=8, ge=1, le=20, strict=True)


class ReadingCommand(BaseModel):
    """Set one's rating on the club scale or progress on the current book."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    operation: Literal["rate", "progress"]
    book_id: uuid.UUID
    rating: float | None = Field(default=None, allow_inf_nan=False, strict=True)
    progress: int | None = Field(default=None, ge=0, le=100, strict=True)

    @model_validator(mode="after")
    def validate_operation_fields(self) -> Self:
        """Require exactly the value appropriate to the operation; actor identity is never input."""
        field = "rating" if self.operation == "rate" else "progress"
        if self.model_fields_set != {"operation", "book_id", field} or getattr(self, field) is None:
            msg = f"Supply operation, book_id and {field} only."
            raise ValueError(msg)
        return self
