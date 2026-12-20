"""Ranking and stats on the club Overview: a slim bar shown once the club has ratings (issues #651, #706)."""

import pytest
from django.urls import reverse

from core.models import BookClubRating


def _overview_html(client, book_club) -> str:
    return client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()


@pytest.mark.django_db
class TestOverviewExtrasLinks:
    """The old Personal Ranking and Club Statistics cards are now one slim bar: a Rank button and a stats link."""

    def test_hidden_while_club_has_no_ratings(self, client, user, book_club):
        """A club nobody has rated a book in has nothing to rank or count, so the line is gone."""
        client.force_login(user)
        html = _overview_html(client, book_club)
        assert "data-club-extras" not in html
        assert "Compare Your Books" not in html
        assert "Member &amp; Suggester Stats" not in html

    def test_skipped_ratings_do_not_count(self, client, user, book_club, book):
        """A "didn't read" entry with no rating doesn't unlock the line."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=None)
        client.force_login(user)
        assert "data-club-extras" not in _overview_html(client, book_club)

    def test_links_show_once_someone_rated(self, client, user, other_user, other_membership, book_club, book):
        """Any member's rating shows both links, even to a member who hasn't rated."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=other_user, rating=4)
        client.force_login(user)
        html = _overview_html(client, book_club)
        assert "data-club-extras" in html
        assert f'href="{reverse("comparison", args=[book_club.id])}"' in html
        assert f'href="{reverse("book_club_stats", args=[book_club.id])}"' in html
        assert "Rank your books" in html
        assert "Club stats" in html
        assert " new</span>" not in html

    def test_unranked_count_shows_on_rank_link(self, client, user, book_club, book):
        """Books you rated but haven't ranked show as a small count on the link."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4)
        client.force_login(user)
        assert "1 new</span>" in _overview_html(client, book_club)

    def test_old_section_headings_are_gone(self, client, user, book_club, book):
        """No more full-card sections for these two links."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4)
        client.force_login(user)
        html = _overview_html(client, book_club)
        assert ">Personal Ranking<" not in html
        assert ">Club Statistics<" not in html

    def test_rank_your_books_is_a_button(self, client, user, book_club, book):
        """Ranking is a call to action members use, so it's a real button, filled when there's something new (#706)."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4)
        client.force_login(user)
        html = _overview_html(client, book_club)
        rank = html.split("data-rank-books", 1)[0].rsplit("<a ", 1)[1]
        assert "pg-btn" in rank
        assert "pg-btn-primary" in rank

    def test_rank_button_is_outlined_with_nothing_new(
        self, client, user, other_user, other_membership, book_club, book
    ):
        """With nothing waiting to be ranked, the button stays but is outlined, not filled."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=other_user, rating=4)
        client.force_login(user)
        html = _overview_html(client, book_club)
        rank = html.split("data-rank-books", 1)[0].rsplit("<a ", 1)[1]
        assert "pg-btn-outline" in rank
