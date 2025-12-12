"""Core middleware for request processing."""

from __future__ import annotations

import zoneinfo
from typing import TYPE_CHECKING

from datastar_py.django import DatastarResponse
from datastar_py.django import ServerSentEventGenerator as SSE
from django.http import HttpResponsePermanentRedirect, HttpResponseRedirect
from django.utils import timezone

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest, HttpResponse, StreamingHttpResponse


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
        # Read timezone from cookie (primary) or session (fallback)
        tzname = request.COOKIES.get("django_timezone") or request.session.get("django_timezone")
        if tzname:
            timezone.activate(zoneinfo.ZoneInfo(tzname))
            # Sync cookie value to session if different
            if request.session.get("django_timezone") != tzname:
                request.session["django_timezone"] = tzname
        else:
            timezone.deactivate()
        return self.get_response(request)


class DatastarRedirectMiddleware:
    """Convert Django redirects to Datastar redirects for Datastar requests.

    When a view returns a redirect (302/301) and the request came from Datastar
    (detected via 'datastar-request' header), this middleware converts the redirect
    to a Datastar SSE redirect event. This allows views to use standard Django
    redirect() instead of manually constructing JavaScript redirects.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Initialize the middleware with the get_response callable.

        Args:
            get_response: The next middleware or view in the chain.
        """
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse | StreamingHttpResponse:
        """Process the request and convert redirects if needed.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response, potentially converted to a Datastar redirect.
        """
        response = self.get_response(request)

        # Check if this is a Datastar request
        is_datastar = request.headers.get("datastar-request")

        # Check if response is a redirect
        is_redirect = isinstance(response, (HttpResponseRedirect, HttpResponsePermanentRedirect))

        # Convert redirect to Datastar redirect if applicable
        if is_datastar and is_redirect:
            redirect_url = response["Location"]
            redirect_event = SSE.redirect(redirect_url)
            return DatastarResponse(redirect_event)

        return response
