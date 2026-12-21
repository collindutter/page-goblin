"""Tests for historical ratings: rating books the club read after their rating window closed."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubCurrentBookHistory, BookClubRating


@pytest.fixture
def closed_book(book_club, book, second_book, user):
    """A book the club read whose rating window has closed (two books ago, past grace period)."""
    third_book = Book.objects.create(title="Third Book", author="Author")
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    book_club.set_current_book(third_book, user)
    BookClubCurrentBookHistory.objects.filter(book_club=book_club, book=book).update(
        closed_at=timezone.now() - timedelta(days=30),
    )
    assert book_club.can_rate_book(book) is False
    return book


def _rate_url(book_club: BookClub, book: Book) -> str:
    return reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": book.id})


def _detail_url(book_club: BookClub, book: Book) -> str:
    return reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})


class TestCanRateBookHistorically:
    """Tests for BookClub.can_rate_book_historically()."""

    def test_allowed_for_closed_book_without_rating(self, book_club, closed_book, other_user, other_membership):
        """A member who never rated a closed club read can add a historical rating."""
        assert book_club.can_rate_book_historically(closed_book, other_user) is True

    def test_not_allowed_for_book_still_open(self, book_club, book, user):
        """The current book uses the regular rating window, not historical ratings."""
        book_club.set_current_book(book, user)
        assert book_club.can_rate_book_historically(book, user) is False

    def test_not_allowed_for_book_club_never_read(self, book_club, closed_book, user):
        """A book with no closed reading period in this club cannot get a historical rating."""
        unread = Book.objects.create(title="Never Read", author="Nobody")
        assert book_club.can_rate_book_historically(unread, user) is False

    def test_not_allowed_when_user_rated_in_window(self, book_club, closed_book, user):
        """A rating made while the book was open stays locked after it closes."""
        BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=4)
        assert book_club.can_rate_book_historically(closed_book, user) is False

    def test_allowed_when_user_marked_didnt_read(self, book_club, closed_book, user):
        """A member who had no rating value (didn't read) can rate it later."""
        BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=None)
        assert book_club.can_rate_book_historically(closed_book, user) is True

    def test_allowed_when_user_has_historical_rating(self, book_club, closed_book, user):
        """A member can change or remove their own historical rating."""
        BookClubRating.objects.create(
            book_club=book_club, book=closed_book, rated_by_user=user, rating=3, is_historical=True
        )
        assert book_club.can_rate_book_historically(closed_book, user) is True


class TestHistoricalRatingView:
    """Tests for rating closed books through rate_book_view."""

    def test_post_creates_historical_rating(self, client, book_club, closed_book, other_user, other_membership):
        """Rating a closed club read creates a rating flagged as historical."""
        client.force_login(other_user)
        response = client.post(_rate_url(book_club, closed_book), data={"scale": "five_star", "rating": "4.5"})

        assert response.status_code == HTTPStatus.FOUND
        rating = BookClubRating.objects.get(book_club=book_club, book=closed_book, rated_by_user=other_user)
        assert rating.rating == 4.5
        assert rating.is_historical is True

    def test_post_updates_didnt_read_record(self, client, book_club, closed_book, user):
        """A didn't-read record becomes a historical rating."""
        BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=None)
        client.force_login(user)
        client.post(_rate_url(book_club, closed_book), data={"scale": "five_star", "rating": "3"})

        rating = BookClubRating.objects.get(book_club=book_club, book=closed_book, rated_by_user=user)
        assert rating.rating == 3
        assert rating.is_historical is True

    def test_post_does_not_change_rating_from_window(self, client, book_club, closed_book, user):
        """A rating made during the window cannot be changed after it closes."""
        BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=2)
        client.force_login(user)
        client.post(_rate_url(book_club, closed_book), data={"rating": "5"})

        rating = BookClubRating.objects.get(book_club=book_club, book=closed_book, rated_by_user=user)
        assert rating.rating == 2
        assert rating.is_historical is False

    def test_post_rejected_for_book_club_never_read(self, client, book_club, closed_book, user):
        """Books outside the club's reading history still cannot be rated."""
        unread = Book.objects.create(title="Never Read", author="Nobody")
        client.force_login(user)
        client.post(_rate_url(book_club, unread), data={"rating": "5"})

        assert not BookClubRating.objects.filter(book_club=book_club, book=unread).exists()

    def test_delete_removes_historical_rating(self, client, book_club, closed_book, user):
        """A member can remove their own historical rating."""
        BookClubRating.objects.create(
            book_club=book_club, book=closed_book, rated_by_user=user, rating=3, is_historical=True
        )
        client.force_login(user)
        client.delete(_rate_url(book_club, closed_book))

        assert not BookClubRating.objects.filter(book_club=book_club, book=closed_book, rated_by_user=user).exists()

    def test_delete_keeps_rating_from_window(self, client, book_club, closed_book, user):
        """A rating made during the window cannot be removed after it closes."""
        BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=3)
        client.force_login(user)
        client.delete(_rate_url(book_club, closed_book))

        assert BookClubRating.objects.filter(book_club=book_club, book=closed_book, rated_by_user=user).exists()

    def test_regular_rating_is_not_historical(self, client, book_club, book, user):
        """Rating the current book is not flagged as historical."""
        book_club.set_current_book(book, user)
        client.force_login(user)
        client.post(_rate_url(book_club, book), data={"scale": "five_star", "rating": "4"})

        assert BookClubRating.objects.get(book_club=book_club, book=book, rated_by_user=user).is_historical is False


class TestHistoricalRatingDisplay:
    """Tests for how historical ratings appear on pages."""

    def test_detail_shows_form_for_closed_book(self, client, book_club, closed_book, other_user, other_membership):
        """A member without a rating sees the rating form with the historical note."""
        client.force_login(other_user)
        response = client.get(_detail_url(book_club, closed_book))

        assert response.status_code == HTTPStatus.OK
        assert response.context["can_rate_historically"] is True
        assert response.context["rate_form"] is not None
        assert b"you can still add your rating" in response.content
        assert b"Rating closed" not in response.content

    def test_detail_keeps_closed_message_for_rating_from_window(self, client, book_club, closed_book, user):
        """A member who rated during the window sees their locked rating, not a form."""
        BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=4)
        client.force_login(user)
        response = client.get(_detail_url(book_club, closed_book))

        assert response.context["can_rate_historically"] is False
        assert response.context["rate_form"] is None

    def test_detail_marks_historical_ratings(self, client, book_club, closed_book, user, other_user, other_membership):
        """Historical ratings show an asterisk and an explanation."""
        BookClubRating.objects.create(
            book_club=book_club, book=closed_book, rated_by_user=other_user, rating=4, is_historical=True
        )
        client.force_login(user)
        response = client.get(_detail_url(book_club, closed_book))

        assert response.context["has_historical_ratings"] is True
        assert b"* Rated after the club finished the book" in response.content

    def test_detail_has_no_note_without_historical_ratings(self, client, book_club, closed_book, user):
        """No asterisk note when every rating came from the regular window."""
        BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=4)
        client.force_login(user)
        response = client.get(_detail_url(book_club, closed_book))

        assert response.context["has_historical_ratings"] is False
        assert b"Rated after the club finished the book" not in response.content

    def test_my_ratings_marks_historical_ratings(self, client, book_club, closed_book, user):
        """The My Ratings page marks historical ratings."""
        BookClubRating.objects.create(
            book_club=book_club, book=closed_book, rated_by_user=user, rating=4, is_historical=True
        )
        client.force_login(user)
        response = client.get(reverse("user_ratings"))

        assert response.context["has_historical_ratings"] is True
        assert b"* Rated after the club finished the book" in response.content

    def test_reading_history_includes_historical_flag(self, book_club, closed_book, user):
        """Reading history rating data says which ratings are historical."""
        BookClubRating.objects.create(
            book_club=book_club, book=closed_book, rated_by_user=user, rating=4, is_historical=True
        )
        entry = next(e for e in book_club.get_reading_history() if e["book"] == closed_book)

        assert entry["ratings"][0]["is_historical"] is True


class TestHistoricalRatingsAndXOfYPermissions:
    """Historical ratings don't count toward "rated X of the last Y books" rules for voting or suggesting."""

    @pytest.fixture
    def club_with_past_books(self, book_club, book, second_book, user):
        """Two past books and a current one; user rated the current book in its window."""
        current = Book.objects.create(title="Current Book", author="Author")
        for past in (book, second_book):
            book_club.set_current_book(book=past, set_by_user=user)
            book_club.clear_current_book(cleared_by_user=user)
        book_club.set_current_book(book=current, set_by_user=user)
        BookClubRating.objects.create(book_club=book_club, book=current, rated_by_user=user, rating=5)
        return book_club

    @staticmethod
    def _configure(book_club: BookClub, check: str, permission_type: str) -> None:
        config = book_club.get_configuration()
        assert config is not None
        setattr(config, f"{check}_permission_type", permission_type)
        setattr(config, f"{check}_permission_x", 2)
        setattr(config, f"{check}_permission_y", 3)
        config.save()

    @pytest.mark.parametrize(
        ("check", "permission_type"),
        [
            ("voting", "read_x_of_y"),
            ("voting", "current_and_x_of_y"),
            ("suggestor", "read_x_of_y"),
            ("suggestor", "current_and_x_of_y"),
        ],
    )
    @pytest.mark.parametrize("is_historical", [True, False])
    def test_only_window_ratings_count(
        self,
        club_with_past_books,
        book,
        user,
        check,
        permission_type,
        is_historical,
    ):
        """A late rating of a past book does not satisfy X of Y; the same rating made in its window does."""
        self._configure(club_with_past_books, check, permission_type)
        BookClubRating.objects.create(
            book_club=club_with_past_books, book=book, rated_by_user=user, rating=4, is_historical=is_historical
        )

        method = club_with_past_books.can_user_vote if check == "voting" else club_with_past_books.can_user_suggest
        allowed, reason = method(user)

        assert allowed is (not is_historical)
        if is_historical:
            assert "you've rated 1" in reason.lower()
