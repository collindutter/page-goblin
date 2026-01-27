"""Poll schemas for API request/response models."""

from datetime import datetime
from uuid import UUID

from ninja import Schema


class BookOut(Schema):
    """Output schema for a book in a poll option."""

    id: UUID
    title: str
    author: str
    cover_url_small: str | None
    cover_url_medium: str | None


class PollOptionOut(Schema):
    """Output schema for a poll option."""

    id: UUID
    book: BookOut
    option_index: int
    added_by_username: str | None
    vote_count: int


class PollOut(Schema):
    """Output schema for poll details."""

    id: UUID
    title: str
    voting_type: str
    status: str
    poll_opens_at: datetime
    poll_closes_at: datetime
    created_at: datetime
    owned_by_username: str


class PollDetailOut(Schema):
    """Output schema for poll with options."""

    id: UUID
    title: str
    voting_type: str
    status: str
    poll_opens_at: datetime
    poll_closes_at: datetime
    created_at: datetime
    owned_by_username: str
    options: list[PollOptionOut]
    user_has_voted: bool


class VoteIn(Schema):
    """Input schema for submitting a vote."""

    option_ranks: dict[UUID, int]


class VoteOptionOut(Schema):
    """Output schema for a vote option."""

    option_id: UUID
    book_title: str
    rank: int


class VoteOut(Schema):
    """Output schema for user's vote."""

    id: UUID
    poll_id: UUID
    created_at: datetime
    options: list[VoteOptionOut]


class PollCreateIn(Schema):
    """Input schema for creating a poll."""

    title: str = ""
    voting_type: str = "standard"
    poll_opens_at: datetime
    poll_closes_at: datetime


class PollOptionAddIn(Schema):
    """Input schema for adding a book option to a poll."""

    book_title: str
    book_author: str
