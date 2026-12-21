"""Home club cards: full detail for one or two clubs, compact from three; ranking waits for a rating (#658)."""

import pytest
from django.urls import reverse

from core.models import BookClub, BookClubRating


def _home_html(client) -> str:
    return client.get(reverse("index")).content.decode()


def _join_more_clubs(user, count: int) -> list[BookClub]:
    """Make `user` an admin of `count` more clubs."""
    return [BookClub.objects.create_with_admin(f"Extra club {n}", user) for n in range(count)]


@pytest.mark.django_db
class TestHomeClubCardsForOneOrTwoClubs:
    """Most members are in one or two clubs, so their cards keep the full detail."""

    def test_one_club_keeps_full_card(self, client, user, book_club, book):
        """One club: the reading label, the book on its own lines and the View Club row stay."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        client.force_login(user)
        html = _home_html(client)
        assert "pg-club-card-compact" not in html
        assert "Currently reading:" in html
        assert "View Club" in html
        assert "pg-club-book-line" not in html

    def test_two_clubs_keep_full_cards(self, client, user, book_club):
        """Two clubs still get full cards."""
        _join_more_clubs(user, 1)
        client.force_login(user)
        html = _home_html(client)
        assert html.count("View Club") == 2
        assert "pg-club-card-compact" not in html

    def test_action_badge_is_labeled(self, client, user, book_club, book):
        """The number on a club card says what it counts, for example "1 to do"."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        client.force_login(user)
        assert "1 to do</span>" in _home_html(client)


@pytest.mark.django_db
class TestHomeClubCardsForManyClubs:
    """From three clubs, cards get compact so the list stays scannable."""

    def test_three_clubs_get_compact_cards(self, client, user, book_club, book):
        """The club name links the whole card, the book is one line, and there's no View Club row."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        _join_more_clubs(user, 2)
        client.force_login(user)
        html = _home_html(client)
        assert html.count("pg-club-card pg-club-card-compact") == 3
        assert "View Club" not in html
        assert f'href="{reverse("book_club_detail", args=[book_club.id])}" class="pg-club-title-link"' in html
        line = html.split('class="pg-club-book-line"', 1)[1].split("</p>", 1)[0]
        assert book.title in line
        assert f"by {book.author}" in line

    def test_compact_badge_is_labeled(self, client, user, book_club, book):
        """Compact cards label their number too."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        _join_more_clubs(user, 2)
        client.force_login(user)
        assert "1 to do</span>" in _home_html(client)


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
