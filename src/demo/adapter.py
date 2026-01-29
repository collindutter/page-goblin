"""Custom allauth adapter for demo session handling.

Provides custom error messaging for demo rate limiting.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from allauth.account.adapter import DefaultAccountAdapter

from demo.auth import DEMO_PASSWORD, DEMO_USERNAME
from demo.rate_limit import check_demo_rate_limit, get_client_ip

if TYPE_CHECKING:
    from django.http import HttpRequest

# Error key for demo rate limiting (used with adapter.validation_error)
DEMO_RATE_LIMITED_ERROR = "demo_rate_limited"


class DemoAccountAdapter(DefaultAccountAdapter):
    """Account adapter with demo rate limit error handling.

    Checks for demo rate limiting before authentication and raises
    a user-friendly validation error instead of the generic
    'invalid credentials' message.
    """

    error_messages = DefaultAccountAdapter.error_messages | {
        DEMO_RATE_LIMITED_ERROR: "You can only create one demo session per minute. Please wait and try again.",
    }

    def pre_authenticate(self, request: HttpRequest, **credentials) -> None:  # noqa: ANN003
        """Check demo rate limiting before authentication.

        If the user is attempting demo login and is rate limited,
        raise a validation error with a helpful message.
        """
        login_value = credentials.get("username") or credentials.get("login")
        password = credentials.get("password")

        # Check if this is a demo login attempt
        if login_value == DEMO_USERNAME and password == DEMO_PASSWORD:
            client_ip = get_client_ip(request)
            if not check_demo_rate_limit(client_ip):
                raise self.validation_error(DEMO_RATE_LIMITED_ERROR)

        # Continue with normal pre-authentication (rate limiting for failed logins)
        super().pre_authenticate(request, **credentials)
