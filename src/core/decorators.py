"""Custom decorators for view permission and access control.

These decorators provide declarative permission checking for book club
views, automatically verifying membership and admin status while
attaching relevant objects to the request for use in the view.
"""

from __future__ import annotations

from functools import wraps
from typing import TYPE_CHECKING, Any

from django.shortcuts import get_object_or_404

from core.models import BookClub, BookClubMembership

if TYPE_CHECKING:
    from collections.abc import Callable

    from datastar_py.django import DatastarResponse
    from django.http import HttpRequest, HttpResponse


def require_book_club_member(
    view_func: Callable[[HttpRequest, str], HttpResponse | DatastarResponse],
) -> Callable[[HttpRequest, str], HttpResponse | DatastarResponse]:
    """Decorator to require book club membership for a view.

    Verifies that the authenticated user is a member of the specified
    book club. Attaches the book_club and membership objects to the
    request for use in the view.

    Args:
        view_func: The view function to decorate.

    Returns:
        The wrapped view function with membership verification.

    Raises:
        Http404: If the book club does not exist or user is not a member.

    Example:
        @require_GET
        @login_required
        @require_book_club_member
        def book_club_detail_view(request: HttpRequest, book_club_id: str) -> HttpResponse:
            book_club = request.book_club
            membership = request.membership
            # ... view logic ...
    """

    @wraps(view_func)
    def wrapper(request: HttpRequest, book_club_id: str, *args: Any, **kwargs: Any) -> HttpResponse | DatastarResponse:  # noqa: ANN401
        book_club = get_object_or_404(BookClub, id=book_club_id)
        username = str(request.user)
        membership = get_object_or_404(
            BookClubMembership,
            user__username=username,
            book_club=book_club,
        )
        # Attach to request for use in view
        request.book_club = book_club  # type: ignore[attr-defined]
        request.membership = membership  # type: ignore[attr-defined]
        return view_func(request, book_club_id, *args, **kwargs)

    return wrapper


def require_book_club_admin(
    view_func: Callable[[HttpRequest, str], HttpResponse | DatastarResponse],
) -> Callable[[HttpRequest, str], HttpResponse | DatastarResponse]:
    """Decorator to require book club admin privileges for a view.

    Verifies that the authenticated user is an admin member of the
    specified book club. Attaches the book_club and membership objects
    to the request for use in the view.

    Args:
        view_func: The view function to decorate.

    Returns:
        The wrapped view function with admin verification.

    Raises:
        Http404: If the book club does not exist or user is not an admin.

    Example:
        @require_http_methods(["GET", "POST"])
        @login_required
        @require_book_club_admin
        def book_club_manage_view(request: HttpRequest, book_club_id: str) -> HttpResponse:
            book_club = request.book_club
            # ... admin-only logic ...
    """

    @wraps(view_func)
    def wrapper(request: HttpRequest, book_club_id: str, *args: Any, **kwargs: Any) -> HttpResponse | DatastarResponse:  # noqa: ANN401
        book_club = get_object_or_404(BookClub, id=book_club_id)
        username = str(request.user)
        membership = get_object_or_404(
            BookClubMembership,
            user__username=username,
            book_club=book_club,
            is_admin=True,
        )
        # Attach to request for use in view
        request.book_club = book_club  # type: ignore[attr-defined]
        request.membership = membership  # type: ignore[attr-defined]
        return view_func(request, book_club_id, *args, **kwargs)

    return wrapper
