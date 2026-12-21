"""Rating help shows only while it helps: the half-star tip and "Your turn: rate it" (issue #664)."""

import pytest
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
    """The current book card asks for a rating only once the member has started reading."""

    def _prompt_tag(self, html: str) -> str:
        # The tag sits on one line; its data-show expression holds a ">" so don't split on that
        return html.split('class="pg-rate-prompt"', 1)[1].split("\n", 1)[0]

    def test_hidden_at_not_started(self, client, user, reading_club):
        """At 0% ("Not started") the prompt starts hidden and waits for progress."""
        client.force_login(user)
        tag = self._prompt_tag(_overview(client, reading_club))
        assert 'style="display: none"' in tag
        assert "$progress > 0" in tag

    def test_shown_once_reading(self, client, user, reading_club, book):
        """With some progress saved, the prompt shows."""
        BookClubRating.objects.create_or_update_progress(
            book=book, book_club=reading_club, user=user, progress_value=30
        )
        client.force_login(user)
        tag = self._prompt_tag(_overview(client, reading_club))
        assert "display: none" not in tag
