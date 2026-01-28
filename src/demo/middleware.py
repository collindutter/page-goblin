"""Demo session middleware for handling expiry and restrictions."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TYPE_CHECKING

from asgiref.sync import iscoroutinefunction, sync_to_async
from django.contrib.auth import logout
from django.http import HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils import timezone

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest


class DemoSessionMiddleware:
    """Middleware to handle demo session expiry.

    Checks if the authenticated user is a demo user with an expired session.
    If expired, logs them out and redirects to the login page.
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
        """Process the request and check for demo session expiry.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response, or a redirect if demo session expired.
        """
        if self.async_mode:
            return self._async_call(request)

        # Check for expired demo session
        redirect_response = self._check_demo_expiry(request)
        if redirect_response:
            return redirect_response

        return self.get_response(request)

    async def _async_call(self, request: HttpRequest) -> HttpResponse:
        """Handle async get_response call.

        Args:
            request: The incoming HTTP request.

        Returns:
            The HTTP response, or a redirect if demo session expired.
        """
        # Check for expired demo session (wrap sync DB access)
        redirect_response = await sync_to_async(self._check_demo_expiry)(request)
        if redirect_response:
            return redirect_response

        response = self.get_response(request)
        if isinstance(response, Awaitable):
            response = await response

        return response

    def _check_demo_expiry(self, request: HttpRequest) -> HttpResponseRedirect | None:
        """Check if current user's demo session has expired.

        Args:
            request: The incoming HTTP request.

        Returns:
            Redirect response if demo expired, None otherwise.
        """
        if not request.user.is_authenticated:
            return None

        # Check if user is a demo user
        is_demo = getattr(request.user, "is_demo", False)
        if not is_demo:
            return None

        # Check expiry
        demo_expires_at = getattr(request.user, "demo_expires_at", None)
        if demo_expires_at and timezone.now() > demo_expires_at:
            # Session expired - log out user
            logout(request)
            return HttpResponseRedirect(reverse("account_login"))

        return None
