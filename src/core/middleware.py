"""Core middleware for request processing."""

from __future__ import annotations

from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from django.utils import timezone

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest, HttpResponse


class TimezoneMiddleware:
    """Middleware to activate user's timezone from session.

    Activates the timezone stored in the session for each request.
    If no timezone is set in the session, falls back to UTC.

    The user's timezone can be set by sending a POST request with
    a 'timezone' parameter, which will be stored in the session.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Initialize the middleware with the get_response callable.

        Args:
            get_response: The next middleware or view in the chain.
        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Process the request and activate the user's timezone.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response from the next middleware or view.
        """
        # Check if timezone is being set via POST
        if request.method == "POST" and "timezone" in request.POST:
            tzname = request.POST.get("timezone")
            if tzname:
                try:
                    # Validate the timezone
                    ZoneInfo(tzname)
                    request.session["django_timezone"] = tzname
                except Exception:  # noqa: BLE001, S110
                    # Invalid timezone, ignore
                    pass

        # Activate the timezone from session
        tzname = request.session.get("django_timezone")
        if tzname:
            try:
                timezone.activate(ZoneInfo(tzname))
            except Exception:  # noqa: BLE001
                # Invalid timezone in session, deactivate to use UTC
                timezone.deactivate()
        else:
            # No timezone set, use UTC
            timezone.deactivate()

        return self.get_response(request)
