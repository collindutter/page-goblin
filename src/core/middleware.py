"""Core middleware for request processing."""

from __future__ import annotations

import logging
import zoneinfo
from collections.abc import Awaitable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, cast

from asgiref.sync import iscoroutinefunction, sync_to_async
from datastar_py.django import DatastarResponse
from datastar_py.django import ServerSentEventGenerator as SSE
from django.http import HttpResponse, HttpResponsePermanentRedirect, HttpResponseRedirect, StreamingHttpResponse
from django.utils import timezone

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest

    from core.models import User

session_logger = logging.getLogger("core.sessions")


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


def _get_client_ip(request: HttpRequest) -> str:
    """Extract client IP from request, handling proxies.

    Args:
        request: The incoming HTTP request.

    Returns:
        The client IP address.
    """
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        # Take the first IP in the chain (original client)
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


class TimezoneMiddleware:
    """Middleware to activate user's timezone from session.

    Activates the timezone stored in the session for each request.
    If no timezone is set in the session, falls back to UTC.

    The user's timezone can be set by sending a POST request with
    a 'timezone' parameter, which will be stored in the session.
    """

    async_capable = True
    sync_capable = True

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse | Awaitable[HttpResponse]]) -> None:
        """Initialize the middleware with the get_response callable.

        Args:
            get_response: The next middleware or view in the chain.
        """
        self.get_response = get_response
        self.async_mode = iscoroutinefunction(self.get_response)

    def __call__(self, request: HttpRequest) -> HttpResponse | Awaitable[HttpResponse]:
        """Process the request and activate the user's timezone.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response from the next middleware or view.
        """
        if self.async_mode:
            return self._async_call(request)

        # Read timezone from cookie (primary) or session (fallback)
        cookie_tz = request.COOKIES.get("django_timezone")
        session_tz = request.session.get("django_timezone")
        tzname = cookie_tz or session_tz

        if tzname:
            timezone.activate(zoneinfo.ZoneInfo(tzname))
            # Sync cookie value to session if different
            if cookie_tz and cookie_tz != session_tz:
                request.session["django_timezone"] = tzname
        else:
            timezone.deactivate()

        return self.get_response(request)

    async def _async_call(self, request: HttpRequest) -> HttpResponse:
        """Handle async get_response call.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response from the next middleware or view.
        """
        # Read timezone from cookie (primary) or session (fallback)
        cookie_tz = request.COOKIES.get("django_timezone")
        session_tz = await request.session.aget("django_timezone")
        tzname = cookie_tz or session_tz

        if tzname:
            timezone.activate(zoneinfo.ZoneInfo(tzname))
            # Sync cookie value to session if different
            if cookie_tz and cookie_tz != session_tz:
                await request.session.aset("django_timezone", tzname)
        else:
            timezone.deactivate()

        response = self.get_response(request)
        if isinstance(response, Awaitable):
            return await response
        return response


class DatastarRedirectMiddleware:
    """Convert Django redirects to Datastar redirects for Datastar requests.

    When a view returns a redirect (302/301) and the request came from Datastar
    (detected via 'datastar-request' header), this middleware converts the redirect
    to a Datastar SSE redirect event. This allows views to use standard Django
    redirect() instead of manually constructing JavaScript redirects.
    """

    async_capable = True
    sync_capable = True

    def __init__(
        self,
        get_response: Callable[
            [HttpRequest], HttpResponse | StreamingHttpResponse | Awaitable[HttpResponse | StreamingHttpResponse]
        ],
    ) -> None:
        """Initialize the middleware with the get_response callable.

        Args:
            get_response: The next middleware or view in the chain.
        """
        self.get_response = get_response
        self.async_mode = iscoroutinefunction(self.get_response)

    def __call__(
        self, request: HttpRequest
    ) -> HttpResponse | StreamingHttpResponse | Awaitable[HttpResponse | StreamingHttpResponse]:
        """Process the request and convert redirects if needed.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response, potentially converted to a Datastar redirect.
        """
        if self.async_mode:
            return self._async_call(request)

        response = cast("HttpResponse | StreamingHttpResponse", self.get_response(request))
        return self._convert_redirect(request, response)

    async def _async_call(self, request: HttpRequest) -> HttpResponse | StreamingHttpResponse:
        """Handle async request processing.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response, potentially converted to a Datastar redirect.
        """
        response = self.get_response(request)
        if isinstance(response, Awaitable):
            response = await response
        return self._convert_redirect(request, response)

    def _convert_redirect(
        self, request: HttpRequest, response: HttpResponse | StreamingHttpResponse
    ) -> HttpResponse | StreamingHttpResponse:
        """Convert redirect to Datastar format if applicable.

        Args:
            request: The incoming HTTP request.
            response: The response to potentially convert.

        Returns:
            The response, potentially converted to a Datastar redirect.
        """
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


class LastActiveMiddleware:
    """Track user's last activity timestamp.

    Updates the user's last_active field on authenticated requests,
    with throttling to avoid excessive database writes. Only updates
    if the last recorded timestamp is older than the configured threshold.
    """

    async_capable = True
    sync_capable = True

    UPDATE_THRESHOLD_MINUTES = 5

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse | Awaitable[HttpResponse]]) -> None:
        """Initialize the middleware with the get_response callable.

        Args:
            get_response: The next middleware or view in the chain.
        """
        self.get_response = get_response
        self.async_mode = iscoroutinefunction(self.get_response)

    def __call__(self, request: HttpRequest) -> HttpResponse | Awaitable[HttpResponse]:
        """Process the request and update last_active if needed.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response from the next middleware or view.
        """
        if self.async_mode:
            return self._async_call(request)

        response = self.get_response(request)
        self._update_last_active(request)
        return response

    async def _async_call(self, request: HttpRequest) -> HttpResponse:
        """Handle async request processing.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response from the next middleware or view.
        """
        response = self.get_response(request)
        if isinstance(response, Awaitable):
            response = await response
        await sync_to_async(self._update_last_active)(request)
        return response

    def _should_update(self, request: HttpRequest) -> bool:
        """Check if last_active should be updated based on throttle.

        Args:
            request: The incoming HTTP request.

        Returns:
            True if enough time has passed since the last update.
        """
        if not request.user.is_authenticated:
            return False

        last_updated = request.session.get("_last_active_updated")
        if last_updated is None:
            return True

        threshold = timezone.now() - timedelta(minutes=self.UPDATE_THRESHOLD_MINUTES)
        last_updated_dt = datetime.fromisoformat(last_updated)
        if timezone.is_naive(last_updated_dt):
            last_updated_dt = timezone.make_aware(last_updated_dt)
        return last_updated_dt < threshold

    def _update_last_active(self, request: HttpRequest) -> None:
        """Update the user's last_active timestamp if needed.

        Args:
            request: The incoming HTTP request.
        """
        if not self._should_update(request):
            return

        now = timezone.now()
        user = cast("User", request.user)
        user.last_active = now
        user.save(update_fields=["last_active"])
        request.session["_last_active_updated"] = now.isoformat()

        # Emit canonical log for session activity
        log_data: dict[str, str | int | None] = {
            "user_id": user.id,
            "username": user.username,
            "ip": _get_client_ip(request),
            "user_agent": request.META.get("HTTP_USER_AGENT"),
            "path": request.path,
        }
        session_logger.info("session.active %s", _format_logfmt(log_data))
