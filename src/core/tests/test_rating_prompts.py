"""Rating help shows only while it helps: the half-star tip and "Your turn: rate it" (issue #664)."""

import pytest
from django.conf import settings
from django.urls import reverse

from core.models import BookClubRating

HALF_STAR_TIP = "Click between stars for half-star ratings"


def _overview(client, book_club) -> str:
    return client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()


@pytest.fixture
def reading_club(book_club, book):
    """The club, reading `book` now."""
    book_club.current_book = book
    book_club.save(update_fields=["current_book"])
    return book_club


@pytest.mark.django_db
class TestHalfStarTip:
    """The tip is one-time help: it shows until someone's first rating."""

    def test_shows_before_first_rating(self, client, user, reading_club, book):
        """Someone who has never rated sees the tip on the Overview card and the book page."""
        client.force_login(user)
        assert HALF_STAR_TIP in _overview(client, reading_club)
        assert HALF_STAR_TIP in client.get(reverse("book_detail", args=[reading_club.id, book.id])).content.decode()

    def test_gone_after_any_rating(self, client, user, reading_club, book, second_book):
        """A rating of any book, in any club, ends the tip."""
        BookClubRating.objects.create(book_club=reading_club, book=second_book, rated_by_user=user, rating=4)
        client.force_login(user)
        assert HALF_STAR_TIP not in _overview(client, reading_club)
        assert HALF_STAR_TIP not in client.get(reverse("book_detail", args=[reading_club.id, book.id])).content.decode()


@pytest.mark.django_db
class TestRateItPrompt:
    """Members rate from the stars and rarely use the slider, so the ask doesn't wait on progress (Ethan, Dec 20)."""

    def _prompt_tag(self, html: str) -> str:
        return html.split('class="pg-rate-prompt"', 1)[1].split("\n", 1)[0]

    def test_shown_at_not_started(self, client, user, reading_club):
        """At 0% ("Not started") the prompt already shows."""
        client.force_login(user)
        tag = self._prompt_tag(_overview(client, reading_club))
        assert "display: none" not in tag
        assert "$progress" not in tag

    def test_gone_once_rated(self, client, user, reading_club, book):
        """After rating the current book, the prompt is gone."""
        BookClubRating.objects.create(book_club=reading_club, book=book, rated_by_user=user, rating=4)
        client.force_login(user)
        assert 'class="pg-rate-prompt"' not in _overview(client, reading_club)

    def test_stars_come_before_the_slider(self, client, user, reading_club):
        """The stars lead the card; the progress slider sits below them."""
        client.force_login(user)
        html = _overview(client, reading_club)
        assert html.index('id="reading-status"') < html.index('id="reading-progress"')
        css = (settings.BASE_DIR / "css" / "components" / "club-cycle.css").read_text()
        assert "#reading-progress { order: -1" not in css
