"""Permission management utilities for book club access control.

This module provides helper functions to manage group membership for book club roles.
Permissions are assigned to groups (via signals on role creation), and users gain
permissions through group membership.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.models import Group
from guardian.shortcuts import remove_perm

if TYPE_CHECKING:
    from core.models import BookClubMembership, BookClubRole


def assign_role_to_membership(membership: BookClubMembership, role: BookClubRole) -> None:
    """Assign a role to a membership, updating group membership accordingly.

    This clears any existing book club groups for this club and adds the user
    to the new role's group. This handles the edge case where a user might
    somehow end up in multiple groups.

    Args:
        membership: The membership to update.
        role: The role to assign.
    """
    # Remove user from any existing book club groups for this club
    _clear_book_club_groups(membership)

    # Add user to the new role's group
    membership.user.groups.add(role.group)


def revoke_all_permissions(membership: BookClubMembership) -> None:
    """Revoke all permissions from a book club member.

    This removes the user from all groups associated with this book club
    and removes any direct object-level permissions (for backwards compatibility).

    Args:
        membership: The membership to revoke all permissions from.
    """
    _clear_book_club_groups(membership)

    # Also remove any direct permissions (for backwards compatibility with old data)
    remove_perm("core.view_book_club", membership.user, membership.book_club)
    remove_perm("core.manage_book_club", membership.user, membership.book_club)


def _clear_book_club_groups(membership: BookClubMembership) -> None:
    """Remove user from all groups associated with this book club.

    This handles the edge case where a user might be in multiple groups
    for the same book club (which shouldn't happen but provides graceful handling).

    Args:
        membership: The membership whose user should be removed from groups.
    """
    book_club_groups = Group.objects.filter(book_club_role__book_club=membership.book_club)
    membership.user.groups.remove(*book_club_groups)
