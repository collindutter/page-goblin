"""Permission decorators for API endpoints."""

from __future__ import annotations

from functools import wraps
from typing import TYPE_CHECKING

from django.shortcuts import get_object_or_404
from ninja.errors import HttpError

from core.models import BookClub, BookClubMembership, BookClubRole

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

    from django.http import HttpRequest

# Using Callable[..., object] for decorator types to avoid complex ParamSpec issues
# while still being more specific than Any
type DecoratorFunc = Callable[..., object]


def require_membership(func: DecoratorFunc) -> DecoratorFunc:
    """Ensure user is a member of the book club.

    Expects book_club_id as a parameter. Sets request.book_club and request.membership.

    Raises:
        HttpError: 403 if user is not a member.
    """

    @wraps(func)
    def wrapper(request: HttpRequest, book_club_id: UUID, *args: object, **kwargs: object) -> object:
        book_club = get_object_or_404(BookClub, id=book_club_id)
        if not book_club.is_member(request.auth):  # type: ignore[union-attr]
            raise HttpError(403, "You must be a member of this book club")
        request.book_club = book_club  # type: ignore[attr-defined]
        request.membership = BookClubMembership.objects.get(  # type: ignore[attr-defined]
            user=request.auth,  # type: ignore[misc]
            book_club=book_club,
        )
        return func(request, book_club_id, *args, **kwargs)

    return wrapper


def require_role(*role_types: str) -> Callable[[DecoratorFunc], DecoratorFunc]:
    """Ensure user has one of the specified roles.

    Args:
        role_types: Role types to allow (e.g., "admin", "manager").

    Raises:
        HttpError: 403 if user does not have the required role.
    """

    def decorator(func: DecoratorFunc) -> DecoratorFunc:
        @wraps(func)
        def wrapper(request: HttpRequest, book_club_id: UUID, *args: object, **kwargs: object) -> object:
            book_club = get_object_or_404(BookClub, id=book_club_id)
            membership = (
                BookClubMembership.objects.filter(
                    user=request.auth,  # type: ignore[misc]
                    book_club=book_club,
                )
                .select_related("role")
                .first()
            )

            if not membership:
                raise HttpError(403, "You must be a member of this book club")

            if membership.role.role_type not in role_types:
                raise HttpError(403, "Insufficient permissions")

            request.book_club = book_club  # type: ignore[attr-defined]
            request.membership = membership  # type: ignore[attr-defined]
            return func(request, book_club_id, *args, **kwargs)

        return wrapper

    return decorator


def require_admin(func: DecoratorFunc) -> DecoratorFunc:
    """Shortcut decorator requiring admin role."""
    return require_role(BookClubRole.RoleType.ADMIN)(func)


def require_admin_or_manager(func: DecoratorFunc) -> DecoratorFunc:
    """Shortcut decorator requiring admin or manager role."""
    return require_role(BookClubRole.RoleType.ADMIN, BookClubRole.RoleType.MANAGER)(func)
