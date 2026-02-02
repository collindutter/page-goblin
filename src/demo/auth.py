"""Authentication backend for demo sessions.

Intercepts login attempts with demo credentials and creates
isolated ephemeral demo sessions with pre-seeded data.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.contrib.auth.backends import ModelBackend

from demo.rate_limit import get_client_ip

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import User

logger = logging.getLogger(__name__)
demo_logger = logging.getLogger("demo.sessions")


def _format_logfmt(data: dict[str, str | int | None]) -> str:
    """Format key=value pairs as logfmt string."""
    parts = []
    for key, value in data.items():
        if value is None:
            continue
        if isinstance(value, str) and (" " in value or '"' in value or "=" in value):
            escaped = str(value).replace('"', '\\"')
            formatted = f'"{escaped}"'
        else:
            formatted = value
        parts.append(f"{key}={formatted}")
    return " ".join(parts)


# Demo credentials
# Share as: Username: demo-541805, Password: 7f2a9c4e (add "pg" at the beginning)
DEMO_USERNAME = "demo-541805"
DEMO_PASSWORD = "pg7f2a9c4e"  # noqa: S105


class DemoAuthBackend(ModelBackend):
    """Authentication backend that creates ephemeral demo sessions.

    When a user logs in with demo credentials, this backend:
    1. Creates a unique ephemeral demo user
    2. Clones pre-seeded demo data to that user
    3. Returns the demo user for login

    Rate limiting is handled by DemoAccountAdapter.pre_authenticate()
    before this backend is called.

    All other authentication requests are passed through to other backends.
    """

    def authenticate(
        self,
        request: HttpRequest | None,
        username: str | None = None,
        password: str | None = None,
        **kwargs,  # noqa: ANN003
    ) -> User | None:
        """Authenticate a user, handling demo credentials specially.

        Args:
            request: The HTTP request (may be None in some contexts).
            username: The username provided.
            password: The password provided.
            **kwargs: Additional authentication parameters (includes 'login' from allauth).

        Returns:
            User instance if demo auth succeeds, None otherwise.
        """
        # Allauth passes 'login' instead of 'username'
        login_value = username or kwargs.get("login")

        # Only handle demo credentials
        if login_value != DEMO_USERNAME or password != DEMO_PASSWORD:
            return None

        # Need request for logging
        if request is None:
            logger.warning("Demo auth attempted without request context")
            return None

        client_ip = get_client_ip(request)

        from demo.services import create_demo_session  # noqa: PLC0415

        try:
            demo_user = create_demo_session()
        except Exception:
            logger.exception("Failed to create demo session")
            return None
        else:
            # Emit canonical log for demo session creation
            log_data: dict[str, str | int | None] = {
                "user_id": demo_user.id,
                "username": demo_user.username,
                "ip": client_ip,
                "user_agent": request.META.get("HTTP_USER_AGENT"),
                "expires_at": demo_user.demo_expires_at.isoformat() if demo_user.demo_expires_at else None,
            }
            demo_logger.info("demo.session_created %s", _format_logfmt(log_data))
            return demo_user
