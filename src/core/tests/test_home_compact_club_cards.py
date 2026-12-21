"""Home club cards are short and the ranking card waits for a first rating (issue #658)."""

import pytest
from django.urls import reverse

from core.models import BookClubRating


def _home_html(client) -> str:
    return client.get(reverse("index")).content.decode()


@pytest.mark.django_db
class TestHomeCompactClubCards:
    """Club cards drop the "View Club" row and the reading label; badges say what they count."""

    def test_card_title_links_to_club_without_view_club_row(self, client, user, book_club):
        """The club name is the card's link, so there is no separate "View Club" row."""
        client.force_login(user)
        html = _home_html(client)
        assert "View Club" not in html
        assert f'href="{reverse("book_club_detail", args=[book_club.id])}" class="pg-club-title-link"' in html

    def test_book_title_and_author_share_one_line(self, client, user, book_club, book):
        """The current book shows as one line, with no "Currently reading" label on show."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        client.force_login(user)
        html = _home_html(client)
        assert "pg-club-overline" not in html
        line = html.split('class="pg-club-book-line"', 1)[1].split("</p>", 1)[0]
        assert book.title in line
        assert f"by {book.author}" in line

    def test_action_badge_is_labeled(self, client, user, book_club, book):
        """The number on a club card says what it counts, for example "1 to do"."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        client.force_login(user)
        html = _home_html(client)
        assert "1 to do</span>" in html


@pytest.mark.django_db
class TestHomeRankingCard:
    """The global ranking card shows only to people who have rated a book."""

    def test_hidden_before_first_rating(self, client, user, book_club):
        """With no ratings, Home has no ranking card."""
        client.force_login(user)
        html = _home_html(client)
        assert "Global Personal Ranking" not in html
        assert reverse("global_comparison") not in html

    def test_shown_after_a_rating(self, client, user, book_club, book):
        """After a first rating, the ranking card and its button are back."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4)
        client.force_login(user)
        html = _home_html(client)
        assert "Global Personal Ranking" in html
        assert reverse("global_comparison") in html
