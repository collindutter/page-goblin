"""Permission management utilities for book club access control.

This module provides helper functions to assign and revoke object-level
permissions using django-guardian when book club memberships change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from guardian.shortcuts import assign_perm, remove_perm

if TYPE_CHECKING:
    from core.models import BookClub, BookClubMembership, User


def assign_member_permissions(
    user_or_membership: User | BookClubMembership,
    book_club: BookClub | None = None,
) -> None:
    """Assign view permissions to a book club member.

    Args:
        user_or_membership: Either a User object or a BookClubMembership instance.
        book_club: The book club to grant permissions for (required if user_or_membership is a User).
    """
    if hasattr(user_or_membership, "user"):
        # It's a membership
        user = user_or_membership.user
        book_club = user_or_membership.book_club
    else:
        # It's a user
        user = user_or_membership
        if book_club is None:
            msg = "book_club is required when user_or_membership is a User"
            raise ValueError(msg)

    assign_perm("core.view_book_club", user, book_club)


def assign_admin_permissions(
    user_or_membership: User | BookClubMembership,
    book_club: BookClub | None = None,
) -> None:
    """Assign admin permissions to a book club member.

    This grants both view and manage permissions.

    Args:
        user_or_membership: Either a User object or a BookClubMembership instance.
        book_club: The book club to grant permissions for (required if user_or_membership is a User).
    """
    if hasattr(user_or_membership, "user"):
        # It's a membership
        user = user_or_membership.user
        book_club = user_or_membership.book_club
    else:
        # It's a user
        user = user_or_membership
        if book_club is None:
            msg = "book_club is required when user_or_membership is a User"
            raise ValueError(msg)

    assign_perm("core.view_book_club", user, book_club)
    assign_perm("core.manage_book_club", user, book_club)


def revoke_admin_permissions(
    user_or_membership: User | BookClubMembership,
    book_club: BookClub | None = None,
) -> None:
    """Revoke admin permissions from a book club member.

    This removes only the manage permission, leaving view permission intact.

    Args:
        user_or_membership: Either a User object or a BookClubMembership instance.
        book_club: The book club to revoke permissions from (required if user_or_membership is a User).
    """
    if hasattr(user_or_membership, "user"):
        # It's a membership
        user = user_or_membership.user
        book_club = user_or_membership.book_club
    else:
        # It's a user
        user = user_or_membership
        if book_club is None:
            msg = "book_club is required when user_or_membership is a User"
            raise ValueError(msg)

    remove_perm("core.manage_book_club", user, book_club)


def revoke_all_permissions(
    user_or_membership: User | BookClubMembership,
    book_club: BookClub | None = None,
) -> None:
    """Revoke all permissions from a book club member.

    This removes both view and manage permissions.

    Args:
        user_or_membership: Either a User object or a BookClubMembership instance.
        book_club: The book club to revoke permissions from (required if user_or_membership is a User).
    """
    if hasattr(user_or_membership, "user"):
        # It's a membership
        user = user_or_membership.user
        book_club = user_or_membership.book_club
    else:
        # It's a user
        user = user_or_membership
        if book_club is None:
            msg = "book_club is required when user_or_membership is a User"
            raise ValueError(msg)

    remove_perm("core.view_book_club", user, book_club)
    remove_perm("core.manage_book_club", user, book_club)
