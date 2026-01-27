"""User schemas for API responses."""

from ninja import Schema


class UserOut(Schema):
    """Output schema for user profile."""

    id: int
    username: str
    email: str
    first_name: str
    last_name: str
    goodreads_url: str
    profile_picture_url: str | None
