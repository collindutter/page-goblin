"""Authentication router for JWT token endpoints."""

from django.contrib.auth import authenticate
from django.http import HttpRequest
from ninja import Router
from ninja.errors import HttpError
from ninja_jwt.tokens import AccessToken, RefreshToken

from api.schemas.auth import (
    TokenObtainPairInput,
    TokenObtainPairOutput,
    TokenRefreshInput,
    TokenRefreshOutput,
    TokenVerifyInput,
    TokenVerifyOutput,
)

router = Router(tags=["auth"])


@router.post("/token/", response=TokenObtainPairOutput, auth=None)
def obtain_token_pair(request: HttpRequest, payload: TokenObtainPairInput) -> TokenObtainPairOutput:
    """Obtain a JWT token pair (access + refresh) using username and password.

    Returns:
        TokenObtainPairOutput: Access and refresh tokens.

    Raises:
        401: Invalid credentials.
    """
    user = authenticate(request, username=payload.username, password=payload.password)
    if user is None:
        raise HttpError(401, "Invalid credentials")

    refresh = RefreshToken.for_user(user)
    return TokenObtainPairOutput(
        access=str(refresh.access_token),
        refresh=str(refresh),
    )


@router.post("/token/refresh/", response=TokenRefreshOutput, auth=None)
def refresh_token(request: HttpRequest, payload: TokenRefreshInput) -> TokenRefreshOutput:  # noqa: ARG001
    """Refresh an access token using a refresh token.

    Returns:
        TokenRefreshOutput: New access token.

    Raises:
        401: Invalid or expired refresh token.
    """
    try:
        refresh = RefreshToken(payload.refresh)
        return TokenRefreshOutput(access=str(refresh.access_token))
    except Exception:  # noqa: BLE001
        raise HttpError(401, "Invalid or expired refresh token") from None


@router.post("/token/verify/", response=TokenVerifyOutput, auth=None)
def verify_token(request: HttpRequest, payload: TokenVerifyInput) -> TokenVerifyOutput:  # noqa: ARG001
    """Verify if a token is valid.

    Returns:
        TokenVerifyOutput: Whether the token is valid.
    """
    try:
        AccessToken(payload.token)
        return TokenVerifyOutput(valid=True)
    except Exception:  # noqa: BLE001
        raise HttpError(401, "Invalid token") from None
