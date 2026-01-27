"""JWT authentication for the API."""

from typing import Any

from django.http import HttpRequest
from ninja.security import HttpBearer
from ninja_jwt.authentication import JWTAuth as NinjaJWTAuth


class JWTAuth(HttpBearer):
    """JWT Bearer token authentication.

    Uses django-ninja-jwt for token validation.
    """

    def authenticate(self, request: HttpRequest, token: str) -> Any:  # noqa: ANN401
        """Authenticate the request using JWT token.

        Args:
            request: The HTTP request.
            token: The JWT token from the Authorization header.

        Returns:
            The authenticated user or None if authentication fails.
        """
        jwt_auth = NinjaJWTAuth()
        try:
            return jwt_auth.authenticate(request, token)
        except Exception:  # noqa: BLE001
            return None
