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


# Legacy functions for backwards compatibility during migration
# These will be removed once the migration is complete


def assign_member_permissions(membership: BookClubMembership) -> None:
    """Assign view permissions to a book club member.

    Note: This function now uses role-based group assignment when the role
    is available, falling back to direct permission assignment for backwards
    compatibility.

    Args:
        membership: The membership to grant permissions for.
    """
    from core.models import BookClubRole  # noqa: PLC0415

    if membership.role:
        assign_role_to_membership(membership, membership.role)
    else:
        # Fallback: try to get member role
        try:
            role = membership.book_club.get_role(BookClubRole.RoleType.MEMBER)
            assign_role_to_membership(membership, role)
        except BookClubRole.DoesNotExist:
            # Last resort: use direct permission assignment (legacy behavior)
            from guardian.shortcuts import assign_perm  # noqa: PLC0415

            assign_perm("core.view_book_club", membership.user, membership.book_club)


def assign_admin_permissions(membership: BookClubMembership) -> None:
    """Assign admin permissions to a book club member.

    Note: This function now uses role-based group assignment when the role
    is available, falling back to direct permission assignment for backwards
    compatibility.

    Args:
        membership: The membership to grant admin permissions for.
    """
    from core.models import BookClubRole  # noqa: PLC0415

    if membership.role and membership.role.role_type == BookClubRole.RoleType.ADMIN:
        assign_role_to_membership(membership, membership.role)
    else:
        # Fallback: try to get admin role
        try:
            role = membership.book_club.get_role(BookClubRole.RoleType.ADMIN)
            assign_role_to_membership(membership, role)
        except BookClubRole.DoesNotExist:
            # Last resort: use direct permission assignment (legacy behavior)
            from guardian.shortcuts import assign_perm  # noqa: PLC0415

            assign_perm("core.view_book_club", membership.user, membership.book_club)
            assign_perm("core.manage_book_club", membership.user, membership.book_club)


def revoke_admin_permissions(membership: BookClubMembership) -> None:
    """Revoke admin permissions from a book club member.

    This demotes the user to member role, keeping view permission intact.

    Args:
        membership: The membership to revoke admin permissions from.
    """
    from core.models import BookClubRole  # noqa: PLC0415

    try:
        role = membership.book_club.get_role(BookClubRole.RoleType.MEMBER)
        assign_role_to_membership(membership, role)
    except BookClubRole.DoesNotExist:
        # Fallback: use direct permission removal (legacy behavior)
        remove_perm("core.manage_book_club", membership.user, membership.book_club)
