"""Demo isolation guards.

Prevents interactions between demo and real users/book clubs.
Demo users can only interact with demo data; real users can only
interact with real data.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied

if TYPE_CHECKING:
    from core.models import BookClub, User


class DemoIsolationError(PermissionDenied):
    """Raised when a demo/real user interaction is attempted."""


def is_demo_user(user: User) -> bool:
    """Check if a user is a demo user.

    Args:
        user: The user to check.

    Returns:
        True if the user is a demo user, False otherwise.
    """
    return getattr(user, "is_demo", False)


def is_demo_book_club(book_club: BookClub) -> bool:
    """Check if a book club is a demo book club.

    A book club is considered a demo club if ALL of its members are demo users.

    Args:
        book_club: The book club to check.

    Returns:
        True if the book club is a demo club, False otherwise.
    """
    # If club has no members, check via admin membership
    members = book_club.memberships.select_related("user").all()
    if not members.exists():
        return False

    return all(is_demo_user(membership.user) for membership in members)


def check_can_join_book_club(user: User, book_club: BookClub) -> None:
    """Check if a user can join a book club.

    Prevents:
    - Demo users from joining real book clubs
    - Real users from joining demo book clubs

    Args:
        user: The user trying to join.
        book_club: The book club to join.

    Raises:
        DemoIsolationError: If the join would mix demo and real users.
    """
    user_is_demo = is_demo_user(user)
    club_is_demo = is_demo_book_club(book_club)

    if user_is_demo and not club_is_demo:
        msg = "Demo users cannot join regular book clubs."
        raise DemoIsolationError(msg)

    if not user_is_demo and club_is_demo:
        msg = "Cannot join demo book clubs."
        raise DemoIsolationError(msg)


def check_can_add_member(requester: User, target_user: User, book_club: BookClub) -> None:
    """Check if a user can add another user to a book club.

    Prevents:
    - Demo admins from adding real users
    - Real admins from adding demo users

    Args:
        requester: The user performing the add action.
        target_user: The user being added.
        book_club: The book club to add the user to.

    Raises:
        DemoIsolationError: If the add would mix demo and real users.
    """
    requester_is_demo = is_demo_user(requester)
    target_is_demo = is_demo_user(target_user)

    if requester_is_demo != target_is_demo:
        if requester_is_demo:
            msg = "Demo users cannot add regular users to book clubs."
            raise DemoIsolationError(msg)
        msg = "Cannot add demo users to regular book clubs."
        raise DemoIsolationError(msg)

    # Also verify book club matches
    club_is_demo = is_demo_book_club(book_club)
    if target_is_demo != club_is_demo:
        if target_is_demo:
            msg = "Cannot add demo users to regular book clubs."
            raise DemoIsolationError(msg)
        msg = "Cannot add regular users to demo book clubs."
        raise DemoIsolationError(msg)
