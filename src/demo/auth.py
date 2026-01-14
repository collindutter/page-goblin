"""Authentication backend for demo sessions.

Intercepts login attempts with demo credentials and creates
isolated ephemeral demo sessions with pre-seeded data.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.contrib.auth.backends import ModelBackend

from demo.rate_limit import check_demo_rate_limit, get_client_ip

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import User

logger = logging.getLogger(__name__)

# Demo credentials
# Share as: Username: demo-541805, Password: 7f2a9c4e (add "pg" at the beginning)
DEMO_USERNAME = "demo-541805"
DEMO_PASSWORD = "pg7f2a9c4e"  # noqa: S105


class DemoAuthBackend(ModelBackend):
    """Authentication backend that creates ephemeral demo sessions.

    When a user logs in with demo credentials, this backend:
    1. Checks rate limiting (1 session per IP per minute)
    2. Creates a unique ephemeral demo user
    3. Clones pre-seeded demo data to that user
    4. Returns the demo user for login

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

        # Need request for IP-based rate limiting
        if request is None:
            logger.warning("Demo auth attempted without request context")
            return None

        # Check rate limit
        client_ip = get_client_ip(request)
        if not check_demo_rate_limit(client_ip):
            logger.info("Demo login rate limited for IP %s", client_ip)
            return None

        from demo.services import create_demo_session  # noqa: PLC0415

        try:
            demo_user = create_demo_session()
        except Exception:
            logger.exception("Failed to create demo session")
            return None
        else:
            logger.info("Created demo session for IP %s, user %s", client_ip, demo_user.username)
            return demo_user
