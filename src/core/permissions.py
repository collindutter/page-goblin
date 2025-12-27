"""Permission management utilities for book club access control.

This module provides helper functions to manage group membership for book club roles.
Permissions are assigned to groups, not individual users.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import BookClubMembership


def assign_member_permissions(membership: BookClubMembership) -> None:
    """Add user to their role's group.

    Args:
        membership: The membership to grant permissions for.
    """
    membership.role.group.user_set.add(membership.user)


def assign_admin_permissions(membership: BookClubMembership) -> None:
    """Add user to their role's group.

    Args:
        membership: The membership to grant admin permissions for.
    """
    membership.role.group.user_set.add(membership.user)


def revoke_admin_permissions(membership: BookClubMembership) -> None:
    """Move user from admin group to member group.

    Args:
        membership: The membership to revoke admin permissions from.
    """
    from core.models import BookClubRole  # noqa: PLC0415

    admin_role = membership.book_club.get_role(BookClubRole.ADMIN)
    member_role = membership.book_club.get_role(BookClubRole.MEMBER)

    admin_role.group.user_set.remove(membership.user)
    member_role.group.user_set.add(membership.user)


def revoke_all_permissions(membership: BookClubMembership) -> None:
    """Remove user from their role's group.

    Args:
        membership: The membership to revoke all permissions from.
    """
    membership.role.group.user_set.remove(membership.user)
