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
    logger.info("=" * 50)
    logger.info("Starting demo session cleanup task")
    logger.info("Current time: %s", timezone.now())

    # Find expired demo users
    expired_users = User.objects.filter(
        is_demo=True,
        demo_expires_at__lt=timezone.now(),
    )
    expired_count = expired_users.count()
    logger.info("Found %d expired demo users to clean up", expired_count)

    user_count = 0
    for user in expired_users:
        logger.info("Deleting expired demo user: %s (expired at %s)", user.username, user.demo_expires_at)
        # Clean up activity stream actions (generic FK doesn't cascade)
        actions_deleted = Action.objects.filter(actor_object_id=str(user.id)).delete()[0]
        logger.info("  - Deleted %d activity stream actions", actions_deleted)
        user.delete()
        user_count += 1

    # Clean up orphan book clubs (no members left after demo user deletion)
    orphan_clubs = BookClub.objects.filter(memberships__isnull=True)
    orphan_club_names = list(orphan_clubs.values_list("name", flat=True))
    if orphan_club_names:
        logger.info("Found %d orphan book clubs to delete: %s", len(orphan_club_names), orphan_club_names)
    club_result = orphan_clubs.delete()
    club_count = club_result[0]

    # Clean up orphan books (no poll options, ratings, meetings, or current_book refs)
    orphan_books = Book.objects.filter(
        poll_options__isnull=True,
        book_club_ratings__isnull=True,
        meetings__isnull=True,
        current_for_book_clubs__isnull=True,
    )
    orphan_book_titles = list(orphan_books.values_list("title", flat=True))
    if orphan_book_titles:
        logger.info("Found %d orphan books to delete: %s", len(orphan_book_titles), orphan_book_titles)
    book_result = orphan_books.delete()
    book_count = book_result[0]

    result = {
        "expired_users_deleted": user_count,
        "orphan_clubs_deleted": club_count,
        "orphan_books_deleted": book_count,
    }

    logger.info("Demo cleanup completed: %s", result)
    logger.info("=" * 50)
    return result
