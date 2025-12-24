"""Template tags for object-level permission checking."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import template

if TYPE_CHECKING:
    from core.models import BookClub, User

register = template.Library()


@register.simple_tag(takes_context=True)
def is_book_club_admin(context: dict, book_club: BookClub) -> bool:
    """Check if the current user has admin (manage) permission for a book club.

    Args:
        context: The template context (contains request).
        book_club: The book club to check permissions for.

    Returns:
        True if the user has manage_book_club permission, False otherwise.
    """
    request = context.get("request")
    if not request or not hasattr(request, "user"):
        return False

    user: User = request.user
    if not user.is_authenticated:
        return False

    return user.has_perm("core.manage_book_club", book_club)


@register.simple_tag(takes_context=True)
def is_book_club_member(context: dict, book_club: BookClub) -> bool:
    """Check if the current user has member (view) permission for a book club.

    Args:
        context: The template context (contains request).
        book_club: The book club to check permissions for.

    Returns:
        True if the user has view_book_club permission, False otherwise.
    """
    request = context.get("request")
    if not request or not hasattr(request, "user"):
        return False

    user: User = request.user
    if not user.is_authenticated:
        return False

    return user.has_perm("core.view_book_club", book_club)
