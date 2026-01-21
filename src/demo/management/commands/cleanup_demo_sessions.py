"""Management command to clean up expired demo sessions."""

from __future__ import annotations

from actstream.models import Action
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Book, BookClub, User


class Command(BaseCommand):
    """Delete expired demo users and their associated data."""

    help = "Delete expired demo sessions and all associated data"

    def add_arguments(self, parser: object) -> None:
        """Add command arguments."""
        parser.add_argument(  # type: ignore[attr-defined]
            "--all",
            action="store_true",
            help="Delete all demo sessions, not just expired ones",
        )

    def handle(self, *_args: object, **_options: object) -> None:
        """Execute the cleanup of expired demo sessions.

        Finds all demo users whose sessions have expired and deletes them.
        Associated data (memberships, votes, ratings, etc.) is cascaded by
        the database. Activity stream actions require manual cleanup since
        they use generic foreign keys.
        """
        delete_all = _options.get("all", False)

        if delete_all:
            demo_users = User.objects.filter(is_demo=True)
            label = "demo session"
        else:
            demo_users = User.objects.filter(
                is_demo=True,
                demo_expires_at__lt=timezone.now(),
            )
            label = "expired demo session"

        count = demo_users.count()
        if count == 0:
            self.stdout.write(f"No {label}s to clean up.")
            return

        for user in demo_users:
            # Clean up activity stream actions (generic FK doesn't cascade)
            Action.objects.filter(actor_object_id=str(user.id)).delete()
            # Delete user (cascade handles memberships, votes, etc.)
            user.delete()

        self.stdout.write(self.style.SUCCESS(f"Cleaned up {count} {label}{'s' if count != 1 else ''}."))

        # Clean up orphan book clubs (no members left after demo user deletion)
        orphan_clubs = BookClub.objects.filter(memberships__isnull=True)
        club_count = orphan_clubs.count()
        if club_count > 0:
            orphan_clubs.delete()
            plural = "s" if club_count != 1 else ""
            self.stdout.write(self.style.SUCCESS(f"Cleaned up {club_count} orphan book club{plural}."))

        # Clean up orphan books (no poll options, ratings, meetings, or current_book refs)
        orphan_books = Book.objects.filter(
            poll_options__isnull=True,
            book_club_ratings__isnull=True,
            meetings__isnull=True,
            current_for_book_clubs__isnull=True,
        )
        book_count = orphan_books.count()
        if book_count > 0:
            orphan_books.delete()
            plural = "s" if book_count != 1 else ""
            self.stdout.write(self.style.SUCCESS(f"Cleaned up {book_count} orphan book{plural}."))
