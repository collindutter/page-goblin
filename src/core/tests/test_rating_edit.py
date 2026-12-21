"""Tests for editing a rating on the book page (#433) and the "Save rating" label (#432)."""

import re
from datetime import timedelta
from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubConfiguration, BookClubCurrentBookHistory, BookClubRating


@pytest.fixture
def previous_book(book_club, book, second_book, user):
    """The club's previous book, still inside its rating window (open history entry, no meeting yet)."""
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    assert book_club.current_book_id == second_book.id
    assert book_club.can_rate_book(book) is True
    return book


@pytest.fixture
def ten_point(book_club_config):
    """Switch the club to the 10-point scale."""
    book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
    book_club_config.save()
    return book_club_config


def _detail_url(book_club: BookClub, book: Book) -> str:
    return reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})


def _rate_url(book_club: BookClub, book: Book) -> str:
    return reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": book.id})


def _edit_form(html: str) -> str:
    """Return the markup of the edit rating form, or an empty string when the page has none."""
    match = re.search(r"<form[^>]*data-edit-rating.*?</form>", html, re.DOTALL)
    return match.group(0) if match else ""


class TestEditRatingOnBookPage:
    """The book page offers Edit next to Remove while the member can still change their rating."""

    def test_previous_book_shows_edit_and_remove(self, client, book_club, previous_book, user, ten_point):
        """On 10-point clubs, a member who rated the previous book can edit it in place, not only remove it.

        5-star clubs save on tap instead (see test_rating_endpoint.py).
        """
        BookClubRating.objects.create(book_club=book_club, book=previous_book, rated_by_user=user, rating=4)
        client.force_login(user)

        html = client.get(_detail_url(book_club, previous_book)).content.decode()

        assert "Edit rating" in html
        assert "Remove rating" in html
        form = _edit_form(html)
        assert f'action="{_rate_url(book_club, previous_book)}"' in form
        assert "Save rating" in form
        assert "Cancel" in form

    def test_star_rating_prefills(self, client, book_club, previous_book, user):
        """The tap-to-save stars start on the member's current rating."""
        BookClubRating.objects.create(book_club=book_club, book=previous_book, rated_by_user=user, rating=4)
        client.force_login(user)

        response = client.get(_detail_url(book_club, previous_book))

        assert response.context["rate_form"].initial["rating"] == 4
        checked = re.findall(r'value="([\d.]+)"[^>]*\schecked', response.content.decode())
        assert checked == ["4.0"]

    def test_edit_form_prefills_ten_point_rating(self, client, book_club, previous_book, user, ten_point):
        """The number box in the edit form starts on the member's current 10-point rating."""
        BookClubRating.objects.create(
            book_club=book_club,
            book=previous_book,
            rated_by_user=user,
            rating=7.5,
            rating_scale=BookClubRating.RatingScale.TEN_POINT,
        )
        client.force_login(user)

        form = _edit_form(client.get(_detail_url(book_club, previous_book)).content.decode())

        assert 'value="7.5"' in form

    def test_edit_form_not_prefilled_when_club_changed_scale(self, client, book_club, previous_book, user, ten_point):
        """A 5-star rating is not dropped into a 10-point box, where it would mean something else."""
        BookClubRating.objects.create(
            book_club=book_club,
            book=previous_book,
            rated_by_user=user,
            rating=4,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        client.force_login(user)

        response = client.get(_detail_url(book_club, previous_book))

        assert "rating" not in response.context["rate_form"].initial
        assert 'value=""' in _edit_form(response.content.decode())

    def test_no_edit_without_a_rating(self, client, book_club, previous_book, user, ten_point):
        """A member with no rating gets the regular rate form, not Edit."""
        client.force_login(user)

        response = client.get(_detail_url(book_club, previous_book))
        html = response.content.decode()

        assert "Edit rating" not in html
        assert not _edit_form(html)
        assert "Submit Rating" in html
        assert response.context["rate_form"].initial == {}

    def test_no_edit_after_rating_window_closes(self, client, book_club, book, second_book, user):
        """A rating made in the window stays locked once the book closes, so there is nothing to edit."""
        third_book = Book.objects.create(title="Third Book", author="Author")
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)
        BookClubCurrentBookHistory.objects.filter(book_club=book_club, book=book).update(
            closed_at=timezone.now() - timedelta(days=30),
        )
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4)
        client.force_login(user)

        html = client.get(_detail_url(book_club, book)).content.decode()

        assert "Edit rating" not in html
        assert not _edit_form(html)

    def test_saving_edit_updates_rating(self, client, book_club, previous_book, user):
        """Submitting the edit form changes the existing rating instead of adding one."""
        BookClubRating.objects.create(book_club=book_club, book=previous_book, rated_by_user=user, rating=4)
        client.force_login(user)
        detail = _detail_url(book_club, previous_book)

        response = client.post(
            _rate_url(book_club, previous_book), data={"scale": "five_star", "rating": "2.5"}, HTTP_REFERER=detail
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == detail
        ratings = BookClubRating.objects.filter(book_club=book_club, book=previous_book, rated_by_user=user)
        assert ratings.count() == 1
        assert ratings.get().rating == 2.5
        assert ratings.get().is_historical is False

    def test_historical_rating_can_be_edited(self, client, book_club, book, second_book, user, ten_point):
        """A late rating gets Edit too, and editing keeps it marked as late."""
        third_book = Book.objects.create(title="Third Book", author="Author")
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.set_current_book(third_book, user)
        BookClubCurrentBookHistory.objects.filter(book_club=book_club, book=book).update(
            closed_at=timezone.now() - timedelta(days=30),
        )
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=3, is_historical=True)
        client.force_login(user)

        html = client.get(_detail_url(book_club, book)).content.decode()
        assert "Edit rating" in html
        assert _edit_form(html)

        client.post(_rate_url(book_club, book), data={"scale": "ten_point", "rating": "5"})
        rating = BookClubRating.objects.get(book_club=book_club, book=book, rated_by_user=user)
        assert rating.rating == 5
        assert rating.is_historical is True


class TestSaveRatingLabel:
    """The 10-point rating box on the current book card says what its button saves (#432)."""

    def test_ten_point_card_button_says_save_rating(self, client, book_club, book, user, membership, ten_point):
        """The button next to the number box reads "Save rating", not a bare "Save"."""
        book_club.set_current_book(book, user)
        client.force_login(user)

        html = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()

        rating_box = re.search(r'id="reading-status".*?</form>', html, re.DOTALL)
        assert rating_box is not None
        assert re.search(r">\s*Save rating\s*</button>", rating_box.group(0))
        assert not re.search(r">\s*Save\s*</button>", rating_box.group(0))
