"""Tests for BookClub.get_user_ranking_by_suggester and the club stats view."""

from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Book,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubPollOption,
    BookClubRating,
    BookRanking,
)


def _mark_completed(book_club, book, set_by_user, *, suggested_by_user=None, poll=None) -> BookClubCurrentBookHistory:
    """Create a closed current-book-history entry so a book counts as completed."""
    return BookClubCurrentBookHistory.objects.create(
        book_club=book_club,
        book=book,
        set_by_user=set_by_user,
        set_from_poll=poll,
        suggested_by_user=suggested_by_user,
        closed_at=timezone.now(),
    )


@pytest.mark.smoke
class TestGetUserRankingBySuggester:
    """Tests for BookClub.get_user_ranking_by_suggester()."""

    def test_no_completed_books_returns_empty(self, book_club, user, book_club_config):
        """No completed books means an empty suggester list."""
        result = book_club.get_user_ranking_by_suggester(user)

        assert result["suggesters"] == []
        assert result["rating_max"] == 5

    def test_groups_directly_suggested_book_under_suggester(
        self, book_club, user, other_user, other_membership, book, book_club_config
    ):
        """A book suggested via the direct suggested_by_user field is grouped under that user."""
        _mark_completed(book_club, book, user, suggested_by_user=other_user)

        result = book_club.get_user_ranking_by_suggester(user)

        assert len(result["suggesters"]) == 1
        suggester_entry = result["suggesters"][0]
        assert suggester_entry["user"] == other_user
        assert [entry["book"] for entry in suggester_entry["books"]] == [book]

    def test_groups_poll_selected_book_under_suggester(
        self, book_club, user, other_user, other_membership, book, poll, book_club_config
    ):
        """A book selected via a poll is grouped under the option's added_by_user."""
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=other_user)
        _mark_completed(book_club, book, user, poll=poll)

        result = book_club.get_user_ranking_by_suggester(user)

        assert len(result["suggesters"]) == 1
        suggester_entry = result["suggesters"][0]
        assert suggester_entry["user"] == other_user
        assert [entry["book"] for entry in suggester_entry["books"]] == [book]

    def test_books_sorted_by_rating_desc_then_position_then_unrated_last(
        self, book_club, user, other_user, other_membership, book, second_book, book_club_config
    ):
        """Within a suggester, rated books sort by rating desc; unrated books sort last."""
        third_book = Book.objects.create(title="Third Book", author="Third Author")
        _mark_completed(book_club, book, user, suggested_by_user=other_user)
        _mark_completed(book_club, second_book, user, suggested_by_user=other_user)
        _mark_completed(book_club, third_book, user, suggested_by_user=other_user)

        BookClubRating.objects.create_or_update_rating(
            book=book,
            book_club=book_club,
            user=user,
            rating_value=3.0,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        BookClubRating.objects.create_or_update_rating(
            book=second_book,
            book_club=book_club,
            user=user,
            rating_value=4.5,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        # third_book is left unrated by the viewer.

        result = book_club.get_user_ranking_by_suggester(user)

        books = result["suggesters"][0]["books"]
        assert [entry["book"] for entry in books] == [second_book, book, third_book]
        assert books[-1]["rating"] is None

    def test_equal_ratings_broken_by_pairwise_position(
        self, book_club, user, other_user, other_membership, book, second_book, book_club_config
    ):
        """Equal ratings are tie-broken by the viewer's pairwise ranking position."""
        _mark_completed(book_club, book, user, suggested_by_user=other_user)
        _mark_completed(book_club, second_book, user, suggested_by_user=other_user)

        for candidate in (book, second_book):
            BookClubRating.objects.create_or_update_rating(
                book=candidate,
                book_club=book_club,
                user=user,
                rating_value=4.0,
                rating_scale=BookClubRating.RatingScale.FIVE_STAR,
            )

        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=2)

        result = book_club.get_user_ranking_by_suggester(user)

        books = result["suggesters"][0]["books"]
        assert [entry["book"] for entry in books] == [second_book, book]

    def test_rating_normalized_to_current_scale(
        self, book_club, user, other_user, other_membership, book, book_club_config
    ):
        """A five-star rating is normalized to the club's current ten-point scale."""
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()
        _mark_completed(book_club, book, user, suggested_by_user=other_user)

        BookClubRating.objects.create_or_update_rating(
            book=book,
            book_club=book_club,
            user=user,
            rating_value=4.0,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )

        result = book_club.get_user_ranking_by_suggester(user)

        assert result["rating_max"] == 10
        assert result["suggesters"][0]["books"][0]["rating"] == 8.0

    def test_only_viewer_ratings_and_positions_are_used(
        self, book_club, user, other_user, other_membership, book, book_club_config
    ):
        """Another member's rating or ranking of the same book does not leak into the viewer's view."""
        _mark_completed(book_club, book, user, suggested_by_user=other_user)

        BookClubRating.objects.create_or_update_rating(
            book=book,
            book_club=book_club,
            user=other_user,
            rating_value=5.0,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        BookRanking.objects.create(user=other_user, book_club=book_club, book=book, position=1)

        result = book_club.get_user_ranking_by_suggester(user)

        entry = result["suggesters"][0]["books"][0]
        assert entry["rating"] is None
        assert entry["position"] is None

    def test_non_completed_book_excluded(
        self, book_club, user, other_user, other_membership, book, second_book, book_club_config
    ):
        """A book with no closed history entry (still open) is not included."""
        _mark_completed(book_club, book, user, suggested_by_user=other_user)
        BookClubCurrentBookHistory.objects.create(
            book_club=book_club,
            book=second_book,
            set_by_user=user,
            suggested_by_user=other_user,
            closed_at=None,
        )

        result = book_club.get_user_ranking_by_suggester(user)

        books = result["suggesters"][0]["books"]
        assert [entry["book"] for entry in books] == [book]

    def test_suggesters_ordered_by_average_rating_desc(
        self, book_club, user, other_user, membership, other_membership, book, second_book, book_club_config
    ):
        """Suggesters are ordered by the viewer's average rating of their picks, best first."""
        _mark_completed(book_club, book, user, suggested_by_user=other_user)
        _mark_completed(book_club, second_book, user, suggested_by_user=user)

        BookClubRating.objects.create_or_update_rating(
            book=book,
            book_club=book_club,
            user=user,
            rating_value=2.0,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        BookClubRating.objects.create_or_update_rating(
            book=second_book,
            book_club=book_club,
            user=user,
            rating_value=4.5,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )

        result = book_club.get_user_ranking_by_suggester(user)

        assert [entry["user"] for entry in result["suggesters"]] == [user, other_user]

    def test_suggester_with_nothing_rated_sorts_last(
        self, book_club, user, other_user, membership, other_membership, book, second_book, book_club_config
    ):
        """A suggester whose books the viewer hasn't rated at all sorts to the end."""
        _mark_completed(book_club, book, user, suggested_by_user=other_user)
        _mark_completed(book_club, second_book, user, suggested_by_user=user)

        BookClubRating.objects.create_or_update_rating(
            book=book,
            book_club=book_club,
            user=user,
            rating_value=4.0,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )
        # second_book (suggested by the viewer) is left unrated by the viewer.

        result = book_club.get_user_ranking_by_suggester(user)

        assert [entry["user"] for entry in result["suggesters"]] == [other_user, user]
        assert result["suggesters"][1]["average_rating"] is None


@pytest.mark.smoke
class TestBookClubStatsView:
    """Tests for book_club_stats_view."""

    def test_member_get_shows_ranking_by_suggester(
        self, client, user, other_user, other_membership, book, book_club, book_club_config
    ):
        """Member GET renders the viewer's ranking by suggester section."""
        _mark_completed(book_club, book, user, suggested_by_user=other_user)
        BookClubRating.objects.create_or_update_rating(
            book=book,
            book_club=book_club,
            user=user,
            rating_value=4.0,
            rating_scale=BookClubRating.RatingScale.FIVE_STAR,
        )

        client.force_login(user)
        url = reverse("book_club_stats", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["user_ranking_by_suggester"]["suggesters"]
        content = response.content.decode()
        assert other_user.username in content
        assert book.title in content

    def test_non_member_get_returns_404(self, client, other_user, book_club):
        """Non-member GET is rejected with a 404."""
        client.force_login(other_user)
        url = reverse("book_club_stats", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.NOT_FOUND
