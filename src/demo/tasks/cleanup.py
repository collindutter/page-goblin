"""Dramatiq task for cleaning up expired demo sessions."""

from __future__ import annotations

import logging

import dramatiq
from actstream.models import Action
from django.utils import timezone

from core.models import Book, BookClub, User

logger = logging.getLogger(__name__)


@dramatiq.actor(max_retries=3, min_backoff=1000, max_backoff=60000)
def cleanup_expired_demo_sessions_task() -> dict[str, int]:
    """Clean up expired demo sessions and orphaned data.

    This task:
    1. Deletes expired demo users and their activity stream actions
    2. Cleans up orphaned book clubs (no members)
    3. Cleans up orphaned books (no relationships)

    Returns:
        Dict with cleanup statistics.
    """
    logger.info("Starting demo session cleanup task")

    # Find expired demo users
    expired_users = User.objects.filter(
        is_demo=True,
        demo_expires_at__lt=timezone.now(),
    )

    user_count = 0
    for user in expired_users:
        # Clean up activity stream actions (generic FK doesn't cascade)
        Action.objects.filter(actor_object_id=str(user.id)).delete()
        user.delete()
        user_count += 1

    # Clean up orphan book clubs (no members left after demo user deletion)
    club_result = BookClub.objects.filter(memberships__isnull=True).delete()
    club_count = club_result[0]

    # Clean up orphan books (no poll options, ratings, meetings, or current_book refs)
    book_result = Book.objects.filter(
        poll_options__isnull=True,
        book_club_ratings__isnull=True,
        meetings__isnull=True,
        current_for_book_clubs__isnull=True,
    ).delete()
    book_count = book_result[0]

    result = {
        "expired_users_deleted": user_count,
        "orphan_clubs_deleted": club_count,
        "orphan_books_deleted": book_count,
    }

    logger.info("Demo cleanup completed: %s", result)
    return result
