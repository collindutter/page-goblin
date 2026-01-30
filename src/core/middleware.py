"""Core middleware for request processing."""

from __future__ import annotations

import zoneinfo
from collections.abc import Awaitable
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

from asgiref.sync import iscoroutinefunction
from datastar_py.django import DatastarResponse
from datastar_py.django import ServerSentEventGenerator as SSE
from django.http import HttpResponse, HttpResponsePermanentRedirect, HttpResponseRedirect, StreamingHttpResponse
from django.urls import Resolver404, resolve
from django.utils import timezone

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest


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


class NavigationHistoryMiddleware:
    """Track navigation history in session for dynamic back navigation.

    Stores visited pages in the session so views can determine where the user
    came from and provide appropriate "back" links. Only tracks successful GET
    requests to HTML pages, excluding API calls and Datastar requests.
    """

    async_capable = True
    sync_capable = True
    SESSION_KEY = "navigation_history"
    MAX_HISTORY = 10
    EXCLUDED_PREFIXES = ("/api/", "/static/", "/__reload__/", "/serviceworker.js")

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
        """Process the request and track navigation history.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response from the next middleware or view.
        """
        if self.async_mode:
            return self._async_call(request)

        # Attach history to request before view
        history = request.session.get(self.SESSION_KEY, [])
        request.navigation_history = history  # type: ignore[attr-defined]

        response = cast("HttpResponse | StreamingHttpResponse", self.get_response(request))

        # After view: record this page if successful GET to HTML page
        self._record_navigation(request, response)
        return response

    async def _async_call(self, request: HttpRequest) -> HttpResponse | StreamingHttpResponse:
        """Handle async request processing.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response from the next middleware or view.
        """
        # Attach history to request before view
        history = await request.session.aget(self.SESSION_KEY, [])
        request.navigation_history = history  # type: ignore[attr-defined]

        response = self.get_response(request)
        if isinstance(response, Awaitable):
            response = await response

        # After view: record this page if successful GET to HTML page
        await self._arecord_navigation(request, response)
        return response

    def _should_record(self, request: HttpRequest, response: HttpResponse | StreamingHttpResponse) -> bool:
        """Check if this request should be recorded in navigation history.

        Args:
            request: The incoming HTTP request.
            response: The HTTP response.

        Returns:
            True if this request should be recorded.
        """
        if request.method != "GET":
            return False
        if response.status_code != HTTPStatus.OK:
            return False
        if any(request.path.startswith(p) for p in self.EXCLUDED_PREFIXES):
            return False
        if request.headers.get("datastar-request"):
            return False
        # Only track authenticated users to avoid session writes for anonymous users
        return request.user.is_authenticated

    def _record_navigation(self, request: HttpRequest, response: HttpResponse | StreamingHttpResponse) -> None:
        """Record this page in navigation history (sync version).

        Args:
            request: The incoming HTTP request.
            response: The HTTP response.
        """
        if not self._should_record(request, response):
            return

        # Resolve view name from URL
        try:
            match = resolve(request.path)
            view_name = match.url_name
        except Resolver404:
            return

        # Don't duplicate consecutive same-page visits
        history: list[dict[str, str]] = request.session.get(self.SESSION_KEY, [])
        if history and history[-1]["path"] == request.path:
            return

        # Add entry and trim to max
        history.append({"path": request.path, "view_name": view_name or ""})
        request.session[self.SESSION_KEY] = history[-self.MAX_HISTORY :]

    async def _arecord_navigation(self, request: HttpRequest, response: HttpResponse | StreamingHttpResponse) -> None:
        """Record this page in navigation history (async version).

        Args:
            request: The incoming HTTP request.
            response: The HTTP response.
        """
        if not self._should_record(request, response):
            return

        # Resolve view name from URL
        try:
            match = resolve(request.path)
            view_name = match.url_name
        except Resolver404:
            return

        # Don't duplicate consecutive same-page visits
        history: list[dict[str, str]] = await request.session.aget(self.SESSION_KEY, [])
        if history and history[-1]["path"] == request.path:
            return

        # Add entry and trim to max
        history.append({"path": request.path, "view_name": view_name or ""})
        await request.session.aset(self.SESSION_KEY, history[-self.MAX_HISTORY :])
