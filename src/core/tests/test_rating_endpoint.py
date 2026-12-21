"""Tests for the single rating endpoint shared by the current book card and the book page."""

import json
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from unittest import mock

import pytest
from django.contrib.messages import get_messages
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubConfiguration, BookClubCurrentBookHistory, BookClubRating

if TYPE_CHECKING:
    from django.http import HttpResponse


@pytest.fixture
def current_book(book_club, book, user):
    """Make 'book' the club's current book."""
    book_club.set_current_book(book, user)
    return book


@pytest.fixture
def ten_point(book_club_config):
    """Switch the club to the 10-point scale."""
    book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
    book_club_config.save()
    return book_club_config


@pytest.fixture
def closed_book(book_club, book, second_book, user):
    """A book the club read whose rating window has closed."""
    third_book = Book.objects.create(title="Third Book", author="Author")
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    book_club.set_current_book(third_book, user)
    BookClubCurrentBookHistory.objects.filter(book_club=book_club, book=book).update(
        closed_at=timezone.now() - timedelta(days=30),
    )
    assert book_club.can_rate_book(book) is False
    return book


def _rate_url(book_club: BookClub, book: Book, *, overview: bool = False) -> str:
    url = reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": book.id})
    return f"{url}?view=overview" if overview else url


def _card_patch(client, book_club: BookClub, book: Book, data: dict) -> HttpResponse:
    return client.patch(
        _rate_url(book_club, book, overview=True),
        data=json.dumps(data),
        content_type="application/json",
        HTTP_DATASTAR_REQUEST="true",
    )


def _messages(response: HttpResponse) -> list[str]:
    return [str(m) for m in get_messages(response.wsgi_request)]


def _rating(book_club: BookClub, book: Book, user) -> BookClubRating | None:
    return BookClubRating.objects.filter(book_club=book_club, book=book, rated_by_user=user).first()


def _saved(book_club: BookClub, book: Book, user) -> BookClubRating:
    rating = _rating(book_club, book, user)
    assert rating is not None
    return rating


class TestOneEndpoint:
    """There is one rating address, and both rating controls use it."""

    def test_old_current_book_address_is_gone(self):
        """The separate current book rating route no longer exists."""
        with pytest.raises(NoReverseMatch):
            reverse("current_book_rating", kwargs={"book_club_id": "00000000-0000-0000-0000-000000000000"})

    def test_card_and_book_page_point_at_same_address(self, client, book_club, current_book, user):
        """The card on the club page and the form on the book page both submit to rate_book."""
        client.force_login(user)
        club_html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
        book_html = client.get(
            reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": current_book.id})
        ).content.decode()

        rate_url = _rate_url(book_club, current_book)
        assert f"{rate_url}?view=overview" in club_html
        assert f'action="{rate_url}"' in book_html
        assert "current-book-rating" not in club_html

    def test_card_star_inputs_are_not_marked_required(self, client, book_club, current_book, user, ten_point):
        """The card's number box keeps its old behaviour: no browser 'required' check."""
        client.force_login(user)
        html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
        card = html.split('id="reading-status"', 1)[1].split("</form>", 1)[0]
        assert 'name="rating"' in card
        assert "required" not in card


class TestCardPatch:
    """PATCH from the current book card (Datastar JSON body)."""

    def test_creates_rating_and_returns_club_page(self, client, book_club, current_book, user):
        """A tap on a star saves the rating and sends the club page back for Datastar to merge."""
        client.force_login(user)

        response = _card_patch(client, book_club, current_book, {"scale": "five_star", "rating": "4", "progress": 0})

        assert response.status_code == HTTPStatus.OK
        assert next(t.name for t in response.templates) == "core/book_club_detail.html"
        rating = _rating(book_club, current_book, user)
        assert rating is not None
        assert float(rating.rating) == 4.0
        assert rating.rating_scale == BookClubRating.RatingScale.FIVE_STAR
        assert rating.is_historical is False
        assert "Rated 'Test Book' 4/5!" in _messages(response)

    def test_updates_existing_rating(self, client, book_club, current_book, user):
        """A second tap on a different star changes the rating."""
        BookClubRating.objects.create(book_club=book_club, book=current_book, rated_by_user=user, rating=2)
        client.force_login(user)

        response = _card_patch(client, book_club, current_book, {"scale": "five_star", "rating": "3.5"})

        assert float(_saved(book_club, current_book, user).rating) == 3.5
        assert "Updated your rating for 'Test Book' to 3.5/5!" in _messages(response)

    def test_ten_point_scale(self, client, book_club, current_book, user, ten_point):
        """The card saves 10-point ratings on 10-point clubs."""
        client.force_login(user)

        response = _card_patch(client, book_club, current_book, {"scale": "ten_point", "rating": "7.5"})

        rating = _saved(book_club, current_book, user)
        assert float(rating.rating) == 7.5
        assert rating.rating_scale == BookClubRating.RatingScale.TEN_POINT
        assert "Rated 'Test Book' 7.5/10!" in _messages(response)

    @pytest.mark.parametrize("value", ["6", "0", "abc"])
    def test_out_of_range_is_rejected(self, client, book_club, current_book, user, value):
        """Five-star clubs reject values outside 0.5-5 from the card too."""
        client.force_login(user)

        response = _card_patch(client, book_club, current_book, {"rating": value})

        assert response.status_code == HTTPStatus.OK
        assert _rating(book_club, current_book, user) is None
        assert _messages(response)

    def test_invalid_json_body(self, client, book_club, current_book, user):
        """A PATCH body that isn't JSON saves nothing and says so."""
        client.force_login(user)

        response = client.patch(
            _rate_url(book_club, current_book, overview=True), data="not json", content_type="application/json"
        )

        assert response.status_code == HTTPStatus.OK
        assert _rating(book_club, current_book, user) is None
        assert "Invalid request data." in _messages(response)

    def test_rates_the_book_in_the_address_not_whatever_is_current(
        self, client, book_club, current_book, second_book, user
    ):
        """If the current book changes after the page loaded, the tap still rates the book shown."""
        book_club.set_current_book(second_book, user)
        client.force_login(user)

        _card_patch(client, book_club, current_book, {"scale": "five_star", "rating": "5"})

        assert float(_saved(book_club, current_book, user).rating) == 5.0
        assert _rating(book_club, second_book, user) is None

    def test_tracks_book_rated_event(self, client, book_club, current_book, user):
        """Saving a rating sends the book_rated analytics event."""
        client.force_login(user)

        with mock.patch("core.views.book_clubs.posthog") as posthog:
            _card_patch(client, book_club, current_book, {"scale": "five_star", "rating": "4"})

        posthog.capture.assert_called_once()
        (event,) = posthog.capture.call_args.args
        props = posthog.capture.call_args.kwargs["properties"]
        assert event == "book_rated"
        assert props["book_id"] == str(current_book.id)
        assert props["is_update"] is False
        assert props["is_historical"] is False

    def test_unchanged_rating_sends_no_event(self, client, book_club, current_book, user):
        """Re-sending the same rating doesn't count as a new rating event."""
        BookClubRating.objects.create(
            book_club=book_club,
            book=current_book,
            rated_by_user=user,
            rating=4,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        client.force_login(user)

        with mock.patch("core.views.book_clubs.posthog") as posthog:
            response = _card_patch(client, book_club, current_book, {"scale": "five_star", "rating": "4"})

        posthog.capture.assert_not_called()
        assert "Your rating for 'Test Book' is already 4" in _messages(response)


class TestCardDelete:
    """DELETE from the current book card."""

    def test_removes_rating_and_returns_club_page(self, client, book_club, current_book, user):
        """Clear removes the rating and sends the club page back."""
        BookClubRating.objects.create(book_club=book_club, book=current_book, rated_by_user=user, rating=4)
        client.force_login(user)

        response = client.delete(_rate_url(book_club, current_book, overview=True), HTTP_DATASTAR_REQUEST="true")

        assert response.status_code == HTTPStatus.OK
        assert next(t.name for t in response.templates) == "core/book_club_detail.html"
        assert _rating(book_club, current_book, user) is None
        assert "Removed your rating for 'Test Book'" in _messages(response)

    def test_nothing_to_remove(self, client, book_club, current_book, user):
        """Clearing with no rating says so."""
        client.force_login(user)

        response = client.delete(_rate_url(book_club, current_book, overview=True))

        assert "You haven't rated this book yet." in _messages(response)


class TestBookPage:
    """The book page keeps posting a form and getting redirected back."""

    def test_post_redirects_back(self, client, book_club, current_book, user):
        """A form post saves and redirects to the page it came from."""
        client.force_login(user)
        detail = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": current_book.id})

        response = client.post(
            _rate_url(book_club, current_book), {"scale": "five_star", "rating": "3"}, HTTP_REFERER=detail
        )

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == detail
        assert float(_saved(book_club, current_book, user).rating) == 3.0

    def test_post_tracks_book_rated_event(self, client, book_club, current_book, user):
        """Ratings from the book page now send the same analytics event as the card."""
        client.force_login(user)

        with mock.patch("core.views.book_clubs.posthog") as posthog:
            client.post(_rate_url(book_club, current_book), {"scale": "five_star", "rating": "3"})

        posthog.capture.assert_called_once()

    def test_delete_redirects_back(self, client, book_club, current_book, user):
        """Remove rating on the book page redirects back (Datastar turns it into a page redirect)."""
        BookClubRating.objects.create(book_club=book_club, book=current_book, rated_by_user=user, rating=4)
        client.force_login(user)

        response = client.delete(_rate_url(book_club, current_book))

        assert response.status_code == HTTPStatus.FOUND
        assert _rating(book_club, current_book, user) is None

    def test_patch_without_overview_redirects(self, client, book_club, current_book, user):
        """PATCH works without ?view=overview and then answers like the book page does."""
        client.force_login(user)

        response = client.patch(
            _rate_url(book_club, current_book),
            data=json.dumps({"scale": "five_star", "rating": "2"}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.FOUND
        assert float(_saved(book_club, current_book, user).rating) == 2.0


class TestRatingWindow:
    """Both controls follow the same rating window rules."""

    def test_closed_book_without_rating_saves_historical(self, client, book_club, closed_book, user):
        """After the window closes, a member with no rating can still add one; it's marked historical."""
        client.force_login(user)

        _card_patch(client, book_club, closed_book, {"scale": "five_star", "rating": "4"})

        rating = _rating(book_club, closed_book, user)
        assert rating is not None
        assert rating.is_historical is True

    def test_closed_book_with_old_rating_is_locked(self, client, book_club, closed_book, user):
        """A rating made in the window can't be changed or removed from either control after it closes."""
        old = BookClubRating.objects.create(book_club=book_club, book=closed_book, rated_by_user=user, rating=2)
        old.rated_at = timezone.now() - timedelta(days=60)
        old.save(update_fields=["rated_at"])
        client.force_login(user)

        patch = _card_patch(client, book_club, closed_book, {"rating": "5"})
        delete = client.delete(_rate_url(book_club, closed_book, overview=True))

        assert float(_saved(book_club, closed_book, user).rating) == 2.0
        assert "'Test Book' is no longer open for ratings." in _messages(patch)
        assert "'Test Book' is no longer open for ratings." in _messages(delete)


class TestAccess:
    """Login and membership are required for every method."""

    @pytest.mark.parametrize("method", ["post", "patch", "delete"])
    def test_login_required(self, client, book_club, current_book, method):
        """Anonymous requests go to the login page."""
        response = getattr(client, method)(_rate_url(book_club, current_book, overview=True))
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    @pytest.mark.parametrize("method", ["post", "patch", "delete"])
    def test_non_member_cannot_rate(self, client, book_club, current_book, other_user, method):
        """Someone outside the club can't rate or remove ratings."""
        client.force_login(other_user)
        response = getattr(client, method)(
            _rate_url(book_club, current_book, overview=True),
            data=json.dumps({"rating": "4"}) if method == "patch" else {"rating": "4"},
            **({"content_type": "application/json"} if method == "patch" else {}),
        )
        assert response.status_code in (HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND)
        assert _rating(book_club, current_book, other_user) is None

    def test_get_not_allowed(self, client, book_club, current_book, user):
        """GET isn't a rating method."""
        client.force_login(user)
        response = client.get(_rate_url(book_club, current_book))
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


def _book_page(client, book_club: BookClub, book: Book) -> str:
    url = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})
    return client.get(url).content.decode()


def _star_form(html: str) -> str:
    """Return the markup of the book page's tap-to-save star form."""
    return html.split('id="book-rating"', 1)[1].split("</form>", 1)[0]


class TestFiveStarBookPageSavesOnTap:
    """On 5-star clubs the book page works like the current book card: tap saves, tap again clears."""

    def test_no_submit_edit_or_remove_buttons(self, client, book_club, current_book, user):
        """Rated or not, the 5-star book page has no Submit, Edit or Remove buttons."""
        client.force_login(user)
        unrated = _book_page(client, book_club, current_book)
        BookClubRating.objects.create(book_club=book_club, book=current_book, rated_by_user=user, rating=4)
        rated = _book_page(client, book_club, current_book)

        for html in (unrated, rated):
            assert "Submit Rating" not in html
            assert "Edit rating" not in html
            assert "Remove rating" not in html
            assert "data-edit-rating" not in html
        assert "Rate this book" in unrated
        assert "Your rating" in rated
        assert "You rated this book <strong>4/5</strong>" in rated

    def test_stars_patch_and_delete_the_single_endpoint(self, client, book_club, current_book, user):
        """A star tap PATCHes rate_book; tapping the same star DELETEs it, like the card."""
        client.force_login(user)
        form = _star_form(_book_page(client, book_club, current_book))
        rate_url = _rate_url(book_club, current_book)

        assert f"@patch('{rate_url}'" in form
        assert f"@delete('{rate_url}'" in form
        assert "clearRatingIfSame(evt, $rating)" in form
        assert 'type="radio"' in form

    def test_clear_helper_is_on_the_page(self, client, book_club, current_book, user):
        """The book page defines the helper the stars use to clear a rating."""
        client.force_login(user)
        assert "function clearRatingIfSame" in _book_page(client, book_club, current_book)

    def test_signal_starts_on_current_rating(self, client, book_club, current_book, user):
        """The rating signal starts on the member's rating so a tap on it clears instead of re-saving."""
        BookClubRating.objects.create(book_club=book_club, book=current_book, rated_by_user=user, rating=3.5)
        client.force_login(user)
        form = _star_form(_book_page(client, book_club, current_book))
        assert 'data-signals:rating="3.5"' in form

    def test_tap_saves_and_redirects_back_to_book_page(self, client, book_club, current_book, user):
        """The PATCH a star tap sends saves the rating and sends the browser back to the book page."""
        client.force_login(user)
        detail = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": current_book.id})

        response = client.patch(
            _rate_url(book_club, current_book),
            data=json.dumps({"scale": "five_star", "rating": "4.5", "showDetails": False}),
            content_type="application/json",
            HTTP_REFERER=detail,
            HTTP_DATASTAR_REQUEST="true",
        )

        assert response.status_code == HTTPStatus.OK  # Datastar redirect event
        assert detail in b"".join(response.streaming_content).decode()  # type: ignore[union-attr]
        assert float(_saved(book_club, current_book, user).rating) == 4.5

    def test_late_rating_note_and_asterisk(self, client, book_club, closed_book, user):
        """Late ratings keep their note before rating and the asterisk after."""
        client.force_login(user)
        assert "you can still add your rating" in _book_page(client, book_club, closed_book)

        BookClubRating.objects.create(
            book_club=book_club, book=closed_book, rated_by_user=user, rating=4, is_historical=True
        )
        html = _book_page(client, book_club, closed_book)
        assert "4/5*" in html
        assert "Rated after the club finished the book" in html
        assert "you can still add your rating" not in html

    def test_ten_point_book_page_keeps_save_buttons(self, client, book_club, current_book, user, ten_point):
        """10-point clubs type a number, so the book page keeps Submit Rating, then Edit and Remove."""
        client.force_login(user)
        assert "Submit Rating" in _book_page(client, book_club, current_book)
        BookClubRating.objects.create(
            book_club=book_club,
            book=current_book,
            rated_by_user=user,
            rating=7.5,
            rating_scale=BookClubRating.RatingScale.TEN_POINT,
        )
        html = _book_page(client, book_club, current_book)
        assert "Edit rating" in html
        assert "Remove rating" in html
        assert 'id="book-rating"' not in html


class TestToastAfterDatastarRedirect:
    """A star tap on the book page redirects through Datastar; its message must still show after."""

    def test_message_survives_datastar_redirect(self, client, book_club, current_book, user):
        """The 'Rated ...' toast shows on the page the browser is sent back to."""
        client.force_login(user)
        detail = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": current_book.id})

        response = client.patch(
            _rate_url(book_club, current_book),
            data=json.dumps({"scale": "five_star", "rating": "4"}),
            content_type="application/json",
            HTTP_REFERER=detail,
            HTTP_DATASTAR_REQUEST="true",
        )
        b"".join(response.streaming_content)  # type: ignore[union-attr]

        assert "Rated &#x27;Test Book&#x27; 4/5!" in client.get(detail).content.decode()
