"""Demo session middleware for handling expiry and restrictions."""

from __future__ import annotations

import random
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

# Run cleanup on ~1% of requests (1 in 100)
CLEANUP_PROBABILITY = 0.01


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

        response = self.get_response(request)

        # Probabilistically clean up expired sessions
        self._maybe_cleanup_expired_sessions()

        return response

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

        # Probabilistically clean up expired sessions (wrap sync DB access)
        await sync_to_async(self._maybe_cleanup_expired_sessions)()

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

    def _maybe_cleanup_expired_sessions(self) -> None:
        """Probabilistically clean up expired demo sessions.

        Runs cleanup on ~1% of requests to avoid the need for external
        schedulers like cron. Uses random sampling to spread the load.
        """
        # Skip cleanup during tests to avoid DB access in tests that don't need it
        import sys  # noqa: PLC0415

        if "pytest" in sys.modules:
            return

        if random.random() > CLEANUP_PROBABILITY:  # noqa: S311
            return

        from actstream.models import Action  # noqa: PLC0415

        from core.models import Book, BookClub, User  # noqa: PLC0415

        expired_users = User.objects.filter(
            is_demo=True,
            demo_expires_at__lt=timezone.now(),
        )

        for user in expired_users:
            # Clean up activity stream actions (generic FK doesn't cascade)
            Action.objects.filter(actor_object_id=str(user.id)).delete()
            user.delete()

        # Clean up orphan book clubs (no members left after demo user deletion)
        BookClub.objects.filter(memberships__isnull=True).delete()

        # Clean up orphan books (no poll options, ratings, meetings, or current_book refs)
        orphan_books = Book.objects.filter(
            poll_options__isnull=True,
            book_club_ratings__isnull=True,
            meetings__isnull=True,
            current_for_book_clubs__isnull=True,
        )
        orphan_books.delete()
