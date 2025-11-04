"""Permission management utilities for book club access control.

This module provides helper functions to assign and revoke object-level
permissions using django-guardian when book club memberships change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from guardian.shortcuts import assign_perm, remove_perm

if TYPE_CHECKING:
    from core.models import BookClubMembership


def assign_member_permissions(membership: BookClubMembership) -> None:
    """Assign view permissions to a book club member.

    Args:
        membership: The membership to grant permissions for.
    """
    # membership.user is now the auth User model, so it works directly with guardian
    assign_perm("core.view_book_club", membership.user, membership.book_club)


def assign_admin_permissions(membership: BookClubMembership) -> None:
    """Assign admin permissions to a book club member.

    This grants both view and manage permissions.

    Args:
        membership: The membership to grant admin permissions for.
    """
    assign_perm("core.view_book_club", membership.user, membership.book_club)
    assign_perm("core.manage_book_club", membership.user, membership.book_club)


def revoke_admin_permissions(membership: BookClubMembership) -> None:
    """Revoke admin permissions from a book club member.

    This removes only the manage permission, leaving view permission intact.

    Args:
        membership: The membership to revoke admin permissions from.
    """
    remove_perm("core.manage_book_club", membership.user, membership.book_club)


def revoke_all_permissions(membership: BookClubMembership) -> None:
    """Revoke all permissions from a book club member.

    This removes both view and manage permissions.

    Args:
        membership: The membership to revoke all permissions from.
    """
    remove_perm("core.view_book_club", membership.user, membership.book_club)
    remove_perm("core.manage_book_club", membership.user, membership.book_club)
