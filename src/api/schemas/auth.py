"""Authentication schemas for JWT token endpoints."""

from ninja import Schema


class TokenObtainPairInput(Schema):
    """Input schema for obtaining a JWT token pair."""

    username: str
    password: str


class TokenObtainPairOutput(Schema):
    """Output schema for JWT token pair."""

    access: str
    refresh: str


class TokenRefreshInput(Schema):
    """Input schema for refreshing an access token."""

    refresh: str


class TokenRefreshOutput(Schema):
    """Output schema for refreshed access token."""

    access: str


class TokenVerifyInput(Schema):
    """Input schema for verifying a token."""

    token: str


class TokenVerifyOutput(Schema):
    """Output schema for token verification."""

    valid: bool
