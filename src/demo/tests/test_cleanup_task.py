"""Tests for demo cleanup Dramatiq task."""

import pytest
from django.utils import timezone

from core.models import Book, BookClub, Meeting, User
from demo.tasks.cleanup import cleanup_expired_demo_sessions_task

# Test constants
MULTIPLE_USERS_COUNT = 3


@pytest.mark.django_db
class TestCleanupExpiredDemoSessionsTask:
    """Tests for cleanup_expired_demo_sessions_task."""

    def test_deletes_expired_demo_users(self, expired_demo_user):
        """Test that expired demo users are deleted."""
        assert User.objects.filter(pk=expired_demo_user.pk).exists()

        result = cleanup_expired_demo_sessions_task()

        assert not User.objects.filter(pk=expired_demo_user.pk).exists()
        assert result["expired_users_deleted"] == 1

    def test_preserves_active_demo_users(self, active_demo_user):
        """Test that active demo users are NOT deleted."""
        result = cleanup_expired_demo_sessions_task()

        assert User.objects.filter(pk=active_demo_user.pk).exists()
        assert result["expired_users_deleted"] == 0

    def test_preserves_regular_users(self, regular_user):
        """Test that regular (non-demo) users are NOT deleted."""
        result = cleanup_expired_demo_sessions_task()

        assert User.objects.filter(pk=regular_user.pk).exists()
        assert result["expired_users_deleted"] == 0

    def test_cleans_up_orphan_book_clubs(self, expired_demo_user):
        """Test that orphan book clubs are deleted after user cleanup."""
        # Create a book club with only the expired demo user
        book_club = BookClub.objects.create_with_admin(
            name="Demo Club",
            admin_user=expired_demo_user,
        )
        club_id = book_club.pk

        result = cleanup_expired_demo_sessions_task()

        assert not BookClub.objects.filter(pk=club_id).exists()
        assert result["orphan_clubs_deleted"] >= 1

    def test_cleans_up_orphan_books(self, db):
        """Test that orphan books (no relationships) are deleted."""
        # Create a book with no relationships
        orphan_book = Book.objects.create(
            title="Orphan Book",
            author="Unknown Author",
        )
        book_id = orphan_book.pk

        result = cleanup_expired_demo_sessions_task()

        assert not Book.objects.filter(pk=book_id).exists()
        assert result["orphan_books_deleted"] >= 1

    def test_preserves_books_with_relationships(self, regular_user):
        """Test that books with relationships are NOT deleted."""
        # Create a book club and book with a meeting
        book_club = BookClub.objects.create_with_admin(
            name="Real Club",
            admin_user=regular_user,
        )
        book = Book.objects.create(
            title="Real Book",
            author="Real Author",
        )
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=regular_user,
            meeting_at=timezone.now(),
            meeting_location="Library",
        )

        cleanup_expired_demo_sessions_task()

        assert Book.objects.filter(pk=book.pk).exists()

    def test_returns_cleanup_statistics(self, expired_demo_user):
        """Test that the task returns proper statistics."""
        result = cleanup_expired_demo_sessions_task()

        assert "expired_users_deleted" in result
        assert "orphan_clubs_deleted" in result
        assert "orphan_books_deleted" in result
        assert all(isinstance(v, int) for v in result.values())

    def test_handles_multiple_expired_users(self, db):
        """Test cleanup with multiple expired demo users."""
        from datetime import timedelta  # noqa: PLC0415

        # Create multiple expired demo users
        for i in range(MULTIPLE_USERS_COUNT):
            User.objects.create_user(
                username=f"demo_expired_{i}",
                email=f"demo_expired_{i}@demo.invalid",
                password=None,
                is_demo=True,
                demo_expires_at=timezone.now() - timedelta(hours=1),
            )

        result = cleanup_expired_demo_sessions_task()

        assert result["expired_users_deleted"] == MULTIPLE_USERS_COUNT
        assert User.objects.filter(is_demo=True).count() == 0
