"""Tests for rating and current book functionality."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClubConfiguration, BookClubCurrentBookHistory, BookClubRating, Meeting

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

    def test_cannot_rate_unrelated_book(self, book_club, book, second_book):
        """Test that a book with no meeting and never current cannot be rated."""
        book_club.current_book = book
        book_club.save()

        # second_book was never current and has no meeting
        assert book_club.can_rate_book(second_book) is False

    def test_cannot_rate_when_no_current_book(self, book_club, book):
        """Test that no books can be rated when there's no current book."""
        book_club.current_book = None
        book_club.save()

        assert book_club.can_rate_book(book) is False

    def test_can_rate_book_with_upcoming_meeting(self, book_club, book, second_book, user):
        """Test that a book with an upcoming meeting can be rated even if not current."""
        # Set second_book as current (book is not current)
        book_club.current_book = second_book
        book_club.save()

        # Create upcoming meeting for book (which is not current)
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() + timedelta(days=7),
            meeting_location="Test Location",
        )

        # book should be ratable because it has an upcoming meeting
        assert book_club.can_rate_book(book) is True

    def test_cannot_rate_book_with_past_meeting_only(self, book_club, book, second_book, user):
        """Test that a book with only a past meeting cannot be rated."""
        # Set second_book as current (book is not current)
        book_club.current_book = second_book
        book_club.save()

        # Create past meeting for book
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # book should not be ratable - only has past meeting
        assert book_club.can_rate_book(book) is False

    def test_can_rate_previous_book(self, book_club, book, second_book, user):
        """Test that the previous book (open history entry) can be rated."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # book is the previous book with an open history entry - should be ratable
        assert book_club.can_rate_book(book) is True

    def test_previous_book_not_rateable_after_meeting_plus_1d(self, book_club, book, second_book, user):
        """Test that the previous book is not rateable if its meeting passed + 1 day."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Create a meeting for book that happened 2 days ago
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(days=2),
            meeting_location="Test Location",
        )

        # book's meeting is > 1 day ago, so it's no longer rateable
        assert book_club.can_rate_book(book) is False

    def test_previous_book_rateable_with_recent_meeting(self, book_club, book, second_book, user):
        """Test that the previous book is rateable if its meeting was within 1 day."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Create a meeting for book that happened 12 hours ago
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(hours=12),
            meeting_location="Test Location",
        )

        # book's meeting is < 1 day ago, so still rateable
        assert book_club.can_rate_book(book) is True

    def test_previous_book_rateable_without_meeting(self, book_club, book, second_book, user):
        """Test that the previous book is rateable when it has no meeting."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # book has no meeting at all - still rateable as previous book
        assert book_club.can_rate_book(book) is True

    def test_cannot_rate_two_books_ago(self, book_club, book, second_book, user):
        """Test that a book two positions back is not rateable after grace period."""
        third_book = Book.objects.create(title="Third Book", author="Author")

        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)

        # Manually expire the grace period for book (two books ago)
        history_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=book)
        history_entry.closed_at = timezone.now() - timedelta(days=2)
        history_entry.save()

        # book should not be ratable - it's two books ago and outside grace period
        assert book_club.can_rate_book(book) is False

    def test_can_rate_book_within_grace_period(self, book_club, book, second_book, user):
        """Test that a recently-closed book can be rated within grace period."""
        third_book = Book.objects.create(title="Third Book", author="Author")

        # A→B→C: A gets closed (two books ago) with recent closed_at
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)

        # book was just closed, should still be ratable within 1-day grace period
        assert book_club.can_rate_book(book) is True

    def test_cannot_rate_book_outside_grace_period(self, book_club, book, second_book, user):
        """Test that a book closed outside grace period cannot be rated."""
        third_book = Book.objects.create(title="Third Book", author="Author")

        # A→B→C: A gets closed (two books ago)
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)

        # Manually set closed_at to 2 days ago (outside 1-day grace period)
        history_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=book)
        history_entry.closed_at = timezone.now() - timedelta(days=2)
        history_entry.save()

        # book should not be ratable - outside grace period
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

    def test_keeps_previous_book_history_entry_open(self, book_club, book, second_book, user):
        """Test that setting a new current book keeps the previous book's entry open."""
        book_club.set_current_book(book, user)
        first_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=book)
        assert first_entry.closed_at is None

        book_club.set_current_book(second_book, user)

        # First entry should still be open (previous book stays rateable)
        first_entry.refresh_from_db()
        assert first_entry.closed_at is None

        # Second entry should be open
        second_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=second_book)
        assert second_entry.closed_at is None

    def test_closes_two_books_ago_history_entry(self, book_club, book, second_book, user):
        """Test that setting a third book closes the first book's entry (two books ago)."""
        third_book = Book.objects.create(title="Third Book", author="Author")

        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)

        # First entry (two books ago) should be closed
        first_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=book)
        assert first_entry.closed_at is not None

        # Second entry (previous book) should still be open
        second_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=second_book)
        assert second_entry.closed_at is None

        # Third entry (current book) should be open
        third_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=third_book)
        assert third_entry.closed_at is None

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

    def test_does_not_close_already_closed_history_entries(self, book_club, book, second_book, user):
        """Test that already-closed entries are not re-closed."""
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

    def test_clear_closes_both_current_and_previous(self, book_club, book, second_book, user):
        """Test that clearing closes both current and previous book entries."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Both entries should be open
        book_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=book)
        second_entry = BookClubCurrentBookHistory.objects.get(book_club=book_club, book=second_book)
        assert book_entry.closed_at is None
        assert second_entry.closed_at is None

        book_club.clear_current_book(user)

        # Both entries should now be closed
        book_entry.refresh_from_db()
        second_entry.refresh_from_db()
        assert book_entry.closed_at is not None
        assert second_entry.closed_at is not None


# ============================================================================
# get_book_pending_rating_closure Tests
# ============================================================================


@pytest.mark.smoke
class TestGetBookPendingRatingClosure:
    """Tests for BookClub.get_book_pending_rating_closure()."""

    def test_returns_none_when_no_current_book(self, book_club):
        """Test that None is returned when there's no current book."""
        assert book_club.get_book_pending_rating_closure() is None

    def test_returns_none_when_no_previous_book(self, book_club, book, user):
        """Test that None is returned when there's only one current book (no previous)."""
        book_club.set_current_book(book, user)

        assert book_club.get_book_pending_rating_closure() is None

    def test_returns_previous_book(self, book_club, book, second_book, user):
        """Test that the previous book is returned when it exists."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        assert book_club.get_book_pending_rating_closure() == book

    def test_returns_none_when_previous_book_meeting_passed(self, book_club, book, second_book, user):
        """Test that None is returned when the previous book's meeting passed + 1 day."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Create a meeting for book that happened 2 days ago
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(days=2),
            meeting_location="Test Location",
        )

        # Meeting passed + 1d, so no book is pending closure
        assert book_club.get_book_pending_rating_closure() is None

    def test_returns_previous_book_with_upcoming_meeting(self, book_club, book, second_book, user):
        """Test that the previous book is returned when its meeting is still upcoming."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Create an upcoming meeting for book
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() + timedelta(days=5),
            meeting_location="Test Location",
        )

        assert book_club.get_book_pending_rating_closure() == book


# ============================================================================
# close_stale_previous_book_entries Tests
# ============================================================================


@pytest.mark.smoke
class TestCloseStaleBookEntries:
    """Tests for BookClub.close_stale_previous_book_entries()."""

    def test_closes_entry_when_meeting_passed_plus_one_day(self, book_club, book, second_book, user):
        """Test that entry is closed when meeting passed + 1 day."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Create meeting that happened 2 days ago
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(days=2),
            meeting_location="Test Location",
        )

        # Entry should still be open before closure
        entry = book_club.current_book_history.get(book=book)
        assert entry.closed_at is None

        # Run closure
        closed_count = book_club.close_stale_previous_book_entries()

        # Entry should now be closed
        entry.refresh_from_db()
        assert closed_count == 1
        assert entry.closed_at is not None

    def test_does_not_close_entry_during_grace_period(self, book_club, book, second_book, user):
        """Test that entry is NOT closed if meeting was < 1 day ago."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Create meeting that happened 12 hours ago
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(hours=12),
            meeting_location="Test Location",
        )

        closed_count = book_club.close_stale_previous_book_entries()

        entry = book_club.current_book_history.get(book=book)
        assert closed_count == 0
        assert entry.closed_at is None

    def test_does_not_close_entry_with_upcoming_meeting(self, book_club, book, second_book, user):
        """Test that entry is NOT closed if meeting is upcoming."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Create upcoming meeting
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() + timedelta(days=5),
            meeting_location="Test Location",
        )

        closed_count = book_club.close_stale_previous_book_entries()

        entry = book_club.current_book_history.get(book=book)
        assert closed_count == 0
        assert entry.closed_at is None

    def test_does_not_close_entry_without_meeting(self, book_club, book, second_book, user):
        """Test that entry without a meeting is NOT auto-closed."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # No meeting for book - should stay open indefinitely
        closed_count = book_club.close_stale_previous_book_entries()

        entry = book_club.current_book_history.get(book=book)
        assert closed_count == 0
        assert entry.closed_at is None

    def test_returns_zero_when_no_current_book(self, book_club):
        """Test that 0 is returned when there's no current book."""
        assert book_club.close_stale_previous_book_entries() == 0

    def test_book_appears_in_reading_history_after_closure(self, book_club, book, second_book, user):
        """Test that a closed stale book appears in reading history."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)

        # Before closure with no meeting: book should NOT be in reading history
        # (temporarily avoid triggering closure by checking directly)
        history_entries = book_club.current_book_history.filter(closed_at__isnull=False)
        assert history_entries.count() == 0

        # Create meeting 2 days ago
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(days=2),
            meeting_location="Test Location",
        )

        # get_reading_history now triggers closure automatically
        history = book_club.get_reading_history()
        assert len(history) == 1
        assert history[0]["book"] == book


# ============================================================================
# get_reading_history Tests
# ============================================================================


@pytest.mark.smoke
class TestGetReadingHistory:
    """Tests for BookClub.get_reading_history()."""

    def test_returns_only_closed_books(self, book_club, book, second_book, user):
        """Test that reading history only includes books with closed_at set."""
        third_book = Book.objects.create(title="Third Book", author="Author")

        # Set A→B→C so that A gets closed (two books ago)
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)

        history = book_club.get_reading_history()

        # Only book (closed two books ago) should appear; second_book is still open as previous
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
        fourth_book = Book.objects.create(title="Fourth Book", author="Author")

        # A→B→C→D: A closed by C, B closed by D
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)
        book_club.set_current_book(fourth_book, user)

        history = book_club.get_reading_history()

        # Most recently closed (second_book, closed by D) should be first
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

    def test_can_rate_book_with_upcoming_meeting(self, client, user, book_club, book, second_book):
        """Test that rating a book with an upcoming meeting succeeds."""
        # Set second_book as current (book is not current)
        book_club.current_book = second_book
        book_club.save()

        # Create upcoming meeting for book
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() + timedelta(days=7),
            meeting_location="Test Location",
        )

        client.force_login(user)
        url = reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.post(url, data={"rating": "5"})

        assert response.status_code == HTTPStatus.FOUND
        # Rating should be created even though book is not current
        assert BookClubRating.objects.filter(book=book, book_club=book_club, rated_by_user=user).exists()


# ============================================================================
# Rating Scale Preservation Tests
# ============================================================================


@pytest.mark.smoke
class TestRatingScalePreservation:
    """Tests for preserving the original rating scale in current book card display.

    When a user rates a book on one scale (e.g., 4.5/5) and the club's rating
    scale is later changed (e.g., to /10), the card should display using the
    original scale the rating was made on.
    """

    def test_user_rating_scale_type_uses_rating_scale_when_user_has_rating(  # noqa: PLR0913
        self, rf, user, book_club, book, book_club_config, membership
    ):
        """Test that user_rating_scale_type uses the rating's scale, not club config."""
        # User rates on /5 scale
        book_club.current_book = book
        book_club.save()
        BookClubRating.objects.create(
            book_club=book_club,
            book=book,
            rated_by_user=user,
            rating=4.5,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )

        # Club changes to /10 scale
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()

        # Get detail context
        request = rf.get("/")
        request.user = user
        context = book_club.get_detail_context(request, membership)

        # user_rating_scale_type should be five_star (from the rating), not ten_point (from config)
        assert context["user_rating_scale_type"] == BookClubConfiguration.RatingScaleType.FIVE_STAR
        # The rating value should be preserved (not normalized)
        assert context["rate_form"].initial["rating"] == 4.5  # noqa: PLR2004

    def test_user_rating_scale_type_uses_config_when_no_rating(  # noqa: PLR0913
        self, rf, user, book_club, book, book_club_config, membership
    ):
        """Test that user_rating_scale_type uses club config when user has no rating."""
        # Club uses /10 scale
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()

        book_club.current_book = book
        book_club.save()

        # User has no rating
        request = rf.get("/")
        request.user = user
        context = book_club.get_detail_context(request, membership)

        # user_rating_scale_type should be ten_point (from config)
        assert context["user_rating_scale_type"] == BookClubConfiguration.RatingScaleType.TEN_POINT
        assert context["rate_form"].initial["rating"] is None

    def test_user_rating_scale_type_preserves_ten_point_rating_when_club_changes_to_five_star(  # noqa: PLR0913
        self, rf, user, book_club, book, book_club_config, membership
    ):
        """Test that a /10 rating is preserved when club changes to /5 scale."""
        # User rates on /10 scale
        book_club.current_book = book
        book_club.save()
        BookClubRating.objects.create(
            book_club=book_club,
            book=book,
            rated_by_user=user,
            rating=8.5,
            rating_scale=BookClubRating.RatingScale.TEN_POINT,
        )

        # Club changes to /5 scale
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.FIVE_STAR
        book_club_config.save()

        # Get detail context
        request = rf.get("/")
        request.user = user
        context = book_club.get_detail_context(request, membership)

        # user_rating_scale_type should be ten_point (from the rating)
        assert context["user_rating_scale_type"] == BookClubConfiguration.RatingScaleType.TEN_POINT
        # The rating value should be preserved (not normalized to 4.25)
        assert context["rate_form"].initial["rating"] == 8.5  # noqa: PLR2004

    def test_user_rating_scale_type_matches_config_when_scales_are_same(  # noqa: PLR0913
        self, rf, user, book_club, book, book_club_config, membership
    ):
        """Test that user_rating_scale_type matches when rating and config scales are same."""
        # Both club and rating use /5 scale
        book_club.current_book = book
        book_club.save()
        BookClubRating.objects.create(
            book_club=book_club,
            book=book,
            rated_by_user=user,
            rating=4.0,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.FIVE_STAR
        book_club_config.save()

        request = rf.get("/")
        request.user = user
        context = book_club.get_detail_context(request, membership)

        assert context["user_rating_scale_type"] == BookClubConfiguration.RatingScaleType.FIVE_STAR
        assert context["rate_form"].initial["rating"] == 4.0  # noqa: PLR2004
