"""Book club schemas for API request/response models."""

from datetime import datetime
from uuid import UUID

from ninja import Schema


class BookClubCreate(Schema):
    """Input schema for creating a book club."""

    name: str


class BookClubJoin(Schema):
    """Input schema for joining a book club."""

    shortcode: str


class BookClubUpdate(Schema):
    """Input schema for updating a book club."""

    name: str | None = None


class BookClubOut(Schema):
    """Output schema for book club details."""

    id: UUID
    name: str
    shortcode: str
    club_picture_url: str | None
    current_book_id: UUID | None
    created_at: datetime


class BookClubListOut(Schema):
    """Output schema for book club in list view."""

    id: UUID
    name: str
    shortcode: str
    club_picture_url: str | None
    member_count: int


class MembershipOut(Schema):
    """Output schema for book club membership."""

    user_id: int
    username: str
    first_name: str
    last_name: str
    role: str
    profile_picture_url: str | None
    joined_at: datetime
