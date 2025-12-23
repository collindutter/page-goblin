"""Tests for rating and current book functionality."""

from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClubCurrentBookHistory, BookClubRating

# ============================================================================
# can_rate_book Tests
# ============================================================================


@pytest.mark.smoke
class TestCanRateBook:
    """Tests for BookClub.can_rate_book()."""

    def test_can_rate_current_book(self, book_club, book):
        """Test that current book can be rated."""
        book_club.current_book = book
        book_club.save()

        assert book_club.can_rate_book(book) is True

    def test_cannot_rate_non_current_book(self, book_club, book, second_book):
        """Test that non-current book cannot be rated."""
        book_club.current_book = book
        book_club.save()

        assert book_club.can_rate_book(second_book) is False

    def test_cannot_rate_when_no_current_book(self, book_club, book):
        """Test that no books can be rated when there's no current book."""
        book_club.current_book = None
        book_club.save()

        assert book_club.can_rate_book(book) is False


# ============================================================================
# set_current_book Tests
# ============================================================================


@pytest.mark.smoke
class TestSetCurrentBook:
    """Tests for BookClub.set_current_book()."""

    def test_creates_history_entry(self, book_club, book, user):
        """Test that setting current book creates a history entry."""
        assert BookClubCurrentBookHistory.objects.filter(book_club=book_club).count() == 0

        book_club.set_current_book(book, user)

        history = BookClubCurrentBookHistory.objects.filter(book_club=book_club)
        assert history.count() == 1
        entry = history.first()
        assert entry is not None
        assert entry.book == book
        assert entry.closed_at is None

    def test_closes_previous_book_history_entry(self, book_club, book, second_book, user):
        """Test that setting a new current book closes the previous book's history entry."""
        book_club.set_current_book(book, user)
        first_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=book)
        assert first_entry.closed_at is None

        book_club.set_current_book(second_book, user)

        # First entry should now be closed
        first_entry.refresh_from_db()
        assert first_entry.closed_at is not None

        # Second entry should be open
        second_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=second_book)
        assert second_entry.closed_at is None

    def test_does_not_close_other_books_history_entries(self, book_club, book, second_book, user):
        """Test that only the previous current book's entry is closed, not other entries."""
        # Create a history entry for a book that was already closed
        old_entry = BookClubCurrentBookHistory.objects.create(
            book_club=book_club,
            book=second_book,
            set_by_user=user,
            closed_at=timezone.now(),
        )

        book_club.set_current_book(book, user)

        # Old entry should still have its original closed_at
        old_entry.refresh_from_db()
        assert old_entry.closed_at is not None


# ============================================================================
# clear_current_book Tests
# ============================================================================


@pytest.mark.smoke
class TestClearCurrentBook:
    """Tests for BookClub.clear_current_book()."""

    def test_closes_current_book_history_entry(self, book_club, book, user):
        """Test that clearing current book closes its history entry."""
        book_club.set_current_book(book, user)
        entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=book)
        assert entry.closed_at is None

        book_club.clear_current_book(user)

        entry.refresh_from_db()
        assert entry.closed_at is not None
        assert book_club.current_book is None

    def test_does_not_close_other_history_entries(self, book_club, book, second_book, user):
        """Test that only the current book's entry is closed."""
        # Create a closed history entry for another book
        old_entry = BookClubCurrentBookHistory.objects.create(
            book_club=book_club,
            book=second_book,
            set_by_user=user,
            closed_at=timezone.now(),
        )
        original_closed_at = old_entry.closed_at

        book_club.set_current_book(book, user)
        book_club.clear_current_book(user)

        # Old entry should still have its original closed_at
        old_entry.refresh_from_db()
        assert old_entry.closed_at == original_closed_at


# ============================================================================
# get_reading_history Tests
# ============================================================================


@pytest.mark.smoke
class TestGetReadingHistory:
    """Tests for BookClub.get_reading_history()."""

    def test_returns_only_closed_books(self, book_club, book, second_book, user):
        """Test that reading history only includes books with closed_at set."""
        # Set first book as current, then switch to second
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        history = book_club.get_reading_history()

        # Only the first book (which is now closed) should appear
        assert len(history) == 1
        assert history[0]["book"] == book

    def test_empty_when_no_closed_books(self, book_club, book, user):
        """Test that reading history is empty when no books have been closed."""
        book_club.set_current_book(book, user)

        history = book_club.get_reading_history()

        assert len(history) == 0

    def test_ordered_by_most_recent_closed(self, book_club, book, second_book, user):
        """Test that reading history is ordered by most recently closed first."""
        third_book = Book.objects.create(title="Third Book", author="Author")

        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)

        history = book_club.get_reading_history()

        # Most recently closed (second_book) should be first
        assert len(history) == 2  # noqa: PLR2004
        assert history[0]["book"] == second_book
        assert history[1]["book"] == book


# ============================================================================
# Rate Book View Tests (Business Logic)
# ============================================================================


@pytest.mark.smoke
class TestRateBookViewRestrictions:
    """Tests for rate_book_view rating restrictions."""

    def test_cannot_rate_non_current_book(self, client, user, book_club, book, second_book):
        """Test that rating a non-current book returns an error."""
        book_club.current_book = book
        book_club.save()
        client.force_login(user)

        url = reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": second_book.id})
        response = client.post(url, data={"rating": "5"})

        # Should redirect (with error message)
        assert response.status_code == HTTPStatus.FOUND
        # No rating should be created
        assert not BookClubRating.objects.filter(book=second_book, book_club=book_club).exists()

    def test_can_rate_current_book(self, client, user, book_club, book):
        """Test that rating the current book succeeds."""
        book_club.current_book = book
        book_club.save()
        client.force_login(user)

        url = reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.post(url, data={"rating": "5"})

        assert response.status_code == HTTPStatus.FOUND
        # Rating should be created
        assert BookClubRating.objects.filter(book=book, book_club=book_club, rated_by_user=user).exists()
