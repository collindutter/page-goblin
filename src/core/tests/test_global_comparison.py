"""Tests for global pairwise comparison ranking functionality."""

from http import HTTPStatus

import pytest
from django.db.models import Q
from django.urls import reverse
from guardian.shortcuts import assign_perm

from core.models import (
    Book,
    BookClub,
    BookClubRating,
    GlobalBookComparison,
    GlobalBookRanking,
    GlobalComparisonSession,
)

# ============================================================================
# GlobalBookComparison Model Tests
# ============================================================================


@pytest.mark.smoke
class TestGlobalBookComparisonManager:
    """Tests for GlobalBookComparisonManager methods."""

    def test_record_comparison_creates_new(self, user, book, second_book):
        """Test that record_comparison creates a new comparison."""
        comparison, created = GlobalBookComparison.objects.record_comparison(
            user=user,
            winner=book,
            loser=second_book,
        )

        assert created is True
        assert comparison.winner == book
        assert comparison.loser == second_book
        assert comparison.user == user

    def test_record_comparison_returns_existing_if_same(self, user, book, second_book):
        """Test that recording the same comparison returns existing without changes."""
        first, _ = GlobalBookComparison.objects.record_comparison(user=user, winner=book, loser=second_book)

        second, created = GlobalBookComparison.objects.record_comparison(user=user, winner=book, loser=second_book)

        assert created is False
        assert first.id == second.id

    def test_record_comparison_updates_if_reversed(self, user, book, second_book):
        """Test that recording reversed comparison updates existing."""
        first, _ = GlobalBookComparison.objects.record_comparison(user=user, winner=book, loser=second_book)

        # Reverse the comparison
        second, created = GlobalBookComparison.objects.record_comparison(user=user, winner=second_book, loser=book)

        assert created is False
        assert first.id == second.id
        second.refresh_from_db()
        assert second.winner == second_book
        assert second.loser == book

    def test_get_comparison_finds_either_direction(self, user, book, second_book):
        """Test that get_comparison finds comparison regardless of direction."""
        GlobalBookComparison.objects.record_comparison(user=user, winner=book, loser=second_book)

        # Should find it in original order
        found = GlobalBookComparison.objects.get_comparison(user, book, second_book)
        assert found is not None
        assert found.winner == book

        # Should also find it in reversed order
        found_reversed = GlobalBookComparison.objects.get_comparison(user, second_book, book)
        assert found_reversed is not None
        assert found_reversed.id == found.id

    def test_for_user_filters_correctly(self, user, other_user, book, second_book):
        """Test that for_user returns only user's comparisons."""
        GlobalBookComparison.objects.record_comparison(user=user, winner=book, loser=second_book)

        user_comparisons = GlobalBookComparison.objects.for_user(user)
        other_comparisons = GlobalBookComparison.objects.for_user(other_user)

        assert user_comparisons.count() == 1
        assert other_comparisons.count() == 0


# ============================================================================
# GlobalBookRanking Model Tests
# ============================================================================


@pytest.mark.smoke
class TestGlobalBookRankingManager:
    """Tests for GlobalBookRankingManager methods."""

    def test_get_user_ranking_returns_ordered_list(self, user, book, second_book):
        """Test that get_user_ranking returns rankings ordered by position."""
        GlobalBookRanking.objects.create(user=user, book=book, position=2)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=1)

        rankings = GlobalBookRanking.objects.get_user_ranking(user)

        assert len(rankings) == 2
        assert rankings[0].position == 1
        assert rankings[0].book == second_book
        assert rankings[1].position == 2
        assert rankings[1].book == book

    def test_rebuild_from_comparisons_single_comparison(self, user, book, second_book):
        """Test rebuild_from_comparisons with a single comparison."""
        GlobalBookComparison.objects.record_comparison(user=user, winner=book, loser=second_book)

        rankings = GlobalBookRanking.objects.rebuild_from_comparisons(user)

        assert len(rankings) == 2
        assert rankings[0].book == book  # Winner should be first
        assert rankings[1].book == second_book

    def test_rebuild_from_comparisons_multiple_books(self, user):
        """Test rebuild_from_comparisons with multiple books and comparisons."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")

        # Comparison order: A beats B, B beats C, A beats C (transitive relationship)
        GlobalBookComparison.objects.record_comparison(user=user, winner=book_a, loser=book_b)
        GlobalBookComparison.objects.record_comparison(user=user, winner=book_b, loser=book_c)
        GlobalBookComparison.objects.record_comparison(user=user, winner=book_a, loser=book_c)

        rankings = GlobalBookRanking.objects.rebuild_from_comparisons(user)

        assert len(rankings) == 3
        assert rankings[0].book == book_a
        assert rankings[1].book == book_b
        assert rankings[2].book == book_c

    def test_rebuild_clears_existing_rankings(self, user, book, second_book):
        """Test that rebuild_from_comparisons clears existing rankings first."""
        # Create an old ranking
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        # Create comparison with reversed order
        GlobalBookComparison.objects.record_comparison(user=user, winner=second_book, loser=book)

        rankings = GlobalBookRanking.objects.rebuild_from_comparisons(user)

        assert len(rankings) == 2
        assert rankings[0].book == second_book  # New winner should be first


@pytest.mark.smoke
class TestGlobalBookRankingManagerRemoveBook:
    """Tests for GlobalBookRankingManager.remove_book."""

    def test_removes_comparisons_and_ranking_row(self, user, book, second_book):
        """Test that removal deletes the book's comparisons and ranking entry."""
        GlobalBookComparison.objects.record_comparison(user=user, winner=book, loser=second_book)
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=2)

        GlobalBookRanking.objects.remove_book(user, book)

        assert not GlobalBookRanking.objects.filter(user=user, book=book).exists()
        assert not GlobalBookComparison.objects.filter(Q(winner=book) | Q(loser=book), user=user).exists()

    def test_recompacts_remaining_positions_preserving_order(self, user):
        """Test removing a mid-list book from a ranking of 4 re-compacts without reshuffling.

        With four rows, a naive single-pass position decrement can transiently
        collide with the unique (user, position) constraint; this exercises that path.
        """
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")
        book_d = Book.objects.create(title="Book D")

        GlobalBookRanking.objects.create(user=user, book=book_a, position=1)
        GlobalBookRanking.objects.create(user=user, book=book_b, position=2)
        GlobalBookRanking.objects.create(user=user, book=book_c, position=3)
        GlobalBookRanking.objects.create(user=user, book=book_d, position=4)

        result = GlobalBookRanking.objects.remove_book(user, book_b)

        assert result.cancelled_session_book_title is None
        rankings = GlobalBookRanking.objects.get_user_ranking(user)
        assert [r.book for r in rankings] == [book_a, book_c, book_d]
        assert [r.position for r in rankings] == [1, 2, 3]

    def test_removing_last_book_leaves_empty_ranking(self, user, book):
        """Test that removing the only ranked book leaves no stranded rows."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        result = GlobalBookRanking.objects.remove_book(user, book)

        assert result.cancelled_session_book_title is None
        assert GlobalBookRanking.objects.filter(user=user).count() == 0

    def test_removal_cancels_active_session_for_different_book(self, user):
        """Test that removal cancels an in-progress session ranking a different book."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")
        book_d = Book.objects.create(title="Book D")

        GlobalBookRanking.objects.create(user=user, book=book_a, position=1)
        GlobalBookRanking.objects.create(user=user, book=book_b, position=2)
        GlobalBookRanking.objects.create(user=user, book=book_c, position=3)

        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=book_d,
            search_state={"low": 0, "high": 2},
        )

        result = GlobalBookRanking.objects.remove_book(user, book_b)

        assert result.cancelled_session_book_title == "Book D"
        assert not GlobalComparisonSession.objects.filter(id=session.id).exists()


@pytest.mark.smoke
class TestGlobalBookRankingManagerRemoveBooks:
    """Tests for GlobalBookRankingManager.remove_books."""

    def test_multi_book_removal_recompacts_positions(self, user):
        """Removing two mid-list books from five re-compacts survivors without colliding.

        With five rows, removing two in bulk and re-compacting in a naive
        single pass could transiently collide with the unique (user, position)
        constraint; this exercises that path.
        """
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")
        book_d = Book.objects.create(title="Book D")
        book_e = Book.objects.create(title="Book E")

        GlobalBookRanking.objects.create(user=user, book=book_a, position=1)
        GlobalBookRanking.objects.create(user=user, book=book_b, position=2)
        GlobalBookRanking.objects.create(user=user, book=book_c, position=3)
        GlobalBookRanking.objects.create(user=user, book=book_d, position=4)
        GlobalBookRanking.objects.create(user=user, book=book_e, position=5)

        result = GlobalBookRanking.objects.remove_books(user, [book_b, book_d])

        assert result.cancelled_session_book_title is None
        rankings = GlobalBookRanking.objects.get_user_ranking(user)
        assert [r.book for r in rankings] == [book_a, book_c, book_e]
        assert [r.position for r in rankings] == [1, 2, 3]

    def test_empty_books_is_safe_noop(self, user, book, second_book):
        """Test that removing an empty set of books touches neither rankings nor sessions."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 0},
        )

        result = GlobalBookRanking.objects.remove_books(user, [])

        assert result.cancelled_session_book_title is None
        assert GlobalBookRanking.objects.filter(user=user, book=book).exists()
        assert GlobalComparisonSession.objects.filter(id=session.id).exists()


@pytest.mark.smoke
class TestGlobalBookRankingDerivedScore:
    """Tests for GlobalBookRanking.derived_score property."""

    def test_single_book_gets_max_score(self, user, book):
        """Test that a single book gets score of 10."""
        ranking = GlobalBookRanking.objects.create(user=user, book=book, position=1)

        assert ranking.derived_score == 10.0

    def test_first_of_two_gets_max_score(self, user, book, second_book):
        """Test that first of two books gets score of 10."""
        ranking1 = GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=2)

        assert ranking1.derived_score == 10.0

    def test_last_of_two_gets_min_score(self, user, book, second_book):
        """Test that last of two books gets score of 0."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        ranking2 = GlobalBookRanking.objects.create(user=user, book=second_book, position=2)

        assert ranking2.derived_score == 0.0

    def test_middle_book_gets_middle_score(self, user):
        """Test that middle book gets proportional score."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")

        GlobalBookRanking.objects.create(user=user, book=book_a, position=1)
        ranking_b = GlobalBookRanking.objects.create(user=user, book=book_b, position=2)
        GlobalBookRanking.objects.create(user=user, book=book_c, position=3)

        # Middle of 3 = (3-2)/(3-1) * 10 = 0.5 * 10 = 5.0
        assert ranking_b.derived_score == 5.0


# ============================================================================
# GlobalComparisonSession Model Tests
# ============================================================================


@pytest.mark.smoke
class TestGlobalComparisonSession:
    """Tests for GlobalComparisonSession model."""

    def test_get_next_comparison_book_returns_middle(self, user, book, second_book):
        """Test that get_next_comparison_book returns middle book."""
        # Set up existing ranking
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=2)

        new_book = Book.objects.create(title="New Book")
        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=new_book,
            search_state={"low": 0, "high": 1},
        )

        next_book = session.get_next_comparison_book()

        # Mid of [0, 1] = 0, so should return position 1 book
        assert next_book == book

    def test_get_next_comparison_book_returns_none_when_complete(self, user, book):
        """Test that get_next_comparison_book returns None when search is complete."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        new_book = Book.objects.create(title="New Book")
        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=new_book,
            search_state={"low": 1, "high": 0},  # low > high means complete
        )

        next_book = session.get_next_comparison_book()

        assert next_book is None

    def test_get_next_comparison_book_returns_none_when_no_rankings(self, user):
        """Test that get_next_comparison_book returns None when no existing rankings."""
        new_book = Book.objects.create(title="New Book")
        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=new_book,
            search_state={},
        )

        next_book = session.get_next_comparison_book()

        assert next_book is None

    def test_record_result_narrows_search_when_new_preferred(self, user, book):
        """Test that record_result narrows search when new book preferred."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        new_book = Book.objects.create(title="New Book")
        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=new_book,
            search_state={"low": 0, "high": 0},
        )

        more_needed = session.record_result(preferred_new_book=True)

        assert more_needed is False
        session.refresh_from_db()
        assert session.search_state["high"] == -1  # Narrowed to before position 0

    def test_record_result_narrows_search_when_existing_preferred(self, user, book, second_book):
        """Test that record_result narrows search when existing book preferred."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=2)

        new_book = Book.objects.create(title="New Book")
        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=new_book,
            search_state={"low": 0, "high": 1},
        )

        more_needed = session.record_result(preferred_new_book=False)

        assert more_needed is True  # Still need to compare
        session.refresh_from_db()
        assert session.search_state["low"] == 1  # Narrowed to after position 0

    def test_get_final_position(self, user):
        """Test that get_final_position returns correct position."""
        new_book = Book.objects.create(title="New Book")
        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=new_book,
            search_state={"low": 2, "high": 1},  # Search complete at position 2
        )

        position = session.get_final_position()

        assert position == 3


# ============================================================================
# Global Comparison View Tests
# ============================================================================


@pytest.fixture
def second_book_club(db, user):
    """A second book club for testing cross-club functionality."""
    club = BookClub.objects.create_with_admin(name="Second Book Club", admin_user=user)
    assign_perm("core.view_book_club", user, club)
    assign_perm("core.manage_book_club", user, club)
    return club


@pytest.mark.smoke
@pytest.mark.django_db
class TestGlobalComparisonView:
    """Tests for global_comparison_view."""

    def test_unauthenticated_redirects(self, client):
        """Test that unauthenticated users are redirected."""
        url = reverse("global_comparison")
        response = client.get(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_authenticated_user_can_access(self, client, user):
        """Test that authenticated users can access global comparison view."""
        client.force_login(user)
        url = reverse("global_comparison")

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK

    def test_shows_unranked_books_from_multiple_clubs(
        self, client, user, book_club, second_book_club, book, second_book
    ):
        """Test that view shows rated books from multiple clubs that aren't ranked yet."""
        # Add books to different clubs and rate them
        book.book_club = book_club
        book.save()
        second_book.book_club = second_book_club
        second_book.save()

        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4.0)
        BookClubRating.objects.create(book_club=second_book_club, book=second_book, rated_by_user=user, rating=3.5)

        client.force_login(user)
        url = reverse("global_comparison")

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        unranked_books = response.context["unranked_books"]
        assert book in unranked_books
        assert second_book in unranked_books

    def test_shows_active_comparison(self, client, user, book, second_book):
        """Test that view shows active comparison when session exists."""
        # Create rankings and session
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 0},
        )

        client.force_login(user)
        url = reverse("global_comparison")

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["comparison"] is not None
        assert response.context["comparison"]["book_a"] == second_book
        assert response.context["comparison"]["book_b"] == book

    def test_post_records_comparison(self, client, user, book, second_book):
        """Test that POST records comparison and updates session."""
        # Create ranking and session
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 0},
        )

        client.force_login(user)
        url = reverse("global_comparison")

        response = client.post(url, {"winner": str(second_book.id), "loser": str(book.id)})

        # Should redirect after completion
        assert response.status_code in [HTTPStatus.OK, HTTPStatus.FOUND]

        # Comparison should be recorded
        comparison = GlobalBookComparison.objects.get(user=user)
        assert comparison.winner == second_book
        assert comparison.loser == book


@pytest.mark.smoke
@pytest.mark.django_db
class TestStartGlobalComparisonSessionView:
    """Tests for start_global_comparison_session_view."""

    def test_unauthenticated_redirects(self, client, book):
        """Test that unauthenticated users are redirected."""
        url = reverse("start_global_comparison", kwargs={"book_id": book.id})
        response = client.post(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_creates_session_for_subsequent_books(self, client, user, book, second_book):
        """Test that session is created for books after the first."""
        # First book already ranked
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        client.force_login(user)
        url = reverse("start_global_comparison", kwargs={"book_id": second_book.id})

        response = client.post(url)

        assert response.status_code == HTTPStatus.FOUND
        session = GlobalComparisonSession.objects.filter(user=user, book_to_rank=second_book).first()
        assert session is not None, "GlobalComparisonSession not created"
        assert session.completed_at is None
        assert session.search_state == {"low": 0, "high": 0}

    def test_already_ranked_book_shows_message(self, client, user, book):
        """Test that trying to rank already-ranked book shows info message."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        client.force_login(user)
        url = reverse("start_global_comparison", kwargs={"book_id": book.id})

        response = client.post(url, follow=True)

        assert response.status_code == HTTPStatus.OK
        messages = list(response.context["messages"])
        assert len(messages) == 1
        assert "already in your global ranking" in str(messages[0])


@pytest.mark.smoke
@pytest.mark.django_db
class TestGlobalUserRankingView:
    """Tests for global_user_ranking_view."""

    def test_unauthenticated_redirects(self, client):
        """Test that unauthenticated users are redirected."""
        url = reverse("global_user_ranking")
        response = client.get(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_authenticated_user_can_access(self, client, user):
        """Test that authenticated users can access global ranking view."""
        client.force_login(user)
        url = reverse("global_user_ranking")

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert "rankings" in response.context

    def test_shows_user_rankings(self, client, user, book, second_book):
        """Test that view shows user's global rankings."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=2)

        client.force_login(user)
        url = reverse("global_user_ranking")

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        rankings = response.context["rankings"]
        assert len(rankings) == 2
        assert rankings[0].book == book
        assert rankings[1].book == second_book

    def test_empty_when_no_rankings(self, client, user):
        """Test that view handles empty rankings gracefully."""
        client.force_login(user)
        url = reverse("global_user_ranking")

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert len(response.context["rankings"]) == 0


@pytest.mark.smoke
class TestGlobalRankingEntryView:
    """Tests for global_ranking_entry_view."""

    def test_unauthenticated_redirects(self, client, book):
        """Test that unauthenticated users are redirected."""
        url = reverse("global_ranking_entry", kwargs={"book_id": book.id})
        response = client.delete(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_removes_ranking_and_redirects_to_compare(self, client, user, book_club, book):
        """Test that removal deletes the ranking and redirects to the global compare page."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4.0)
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        client.force_login(user)
        url = reverse("global_ranking_entry", kwargs={"book_id": book.id})
        response = client.delete(url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("global_comparison")
        assert not GlobalBookRanking.objects.filter(user=user, book=book).exists()

    def test_removed_book_reappears_in_unranked_books(self, client, user, book_club, book):
        """Test that the removed book shows back up in the global compare page's unranked_books."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4.0)
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        client.force_login(user)
        delete_url = reverse("global_ranking_entry", kwargs={"book_id": book.id})
        client.delete(delete_url)

        response = client.get(reverse("global_comparison"))

        assert response.status_code == HTTPStatus.OK
        assert book in response.context["unranked_books"]

    def test_round_trip_remove_then_rerank_lands_at_different_position(
        self, client, user, book_club, book, second_book
    ):
        """Test that a removed book can be re-ranked globally and land somewhere new."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=3.0)
        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=5.0)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=1)
        GlobalBookRanking.objects.create(user=user, book=book, position=2)

        client.force_login(user)
        delete_url = reverse("global_ranking_entry", kwargs={"book_id": book.id})
        client.delete(delete_url)

        # Re-rank, this time preferring `book` over `second_book`.
        start_url = reverse("start_global_comparison", kwargs={"book_id": book.id})
        client.post(start_url)

        response = client.post(reverse("global_comparison"), {"winner": str(book.id), "loser": str(second_book.id)})
        assert response.status_code == HTTPStatus.FOUND

        ranking = GlobalBookRanking.objects.get(user=user, book=book)
        assert ranking.position == 1  # Originally position 2

    def test_removal_cancels_session_and_compare_page_still_loads(self, client, user, book_club, second_book):
        """Regression: removal cancels a different book's session without breaking the compare page."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")

        GlobalBookRanking.objects.create(user=user, book=book_a, position=1)
        GlobalBookRanking.objects.create(user=user, book=book_b, position=2)
        GlobalBookRanking.objects.create(user=user, book=book_c, position=3)

        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=4.0)
        GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 2},
        )

        client.force_login(user)
        delete_url = reverse("global_ranking_entry", kwargs={"book_id": book_b.id})
        response = client.delete(delete_url, follow=True)

        assert response.status_code == HTTPStatus.OK
        assert not GlobalComparisonSession.objects.filter(user=user, book_to_rank=second_book).exists()
        info_messages = [str(m) for m in response.context["messages"]]
        assert any("cancelled" in m for m in info_messages)

        # A subsequent GET should not IndexError against the now-shrunk ranking list.
        get_response = client.get(reverse("global_comparison"))
        assert get_response.status_code == HTTPStatus.OK

    def test_not_ranked_shows_info_message(self, client, user, book):
        """Test that removing an unranked book shows an info message instead of 404."""
        client.force_login(user)
        url = reverse("global_ranking_entry", kwargs={"book_id": book.id})
        response = client.delete(url, follow=True)

        assert response.status_code == HTTPStatus.OK
        messages = list(response.context["messages"])
        assert len(messages) == 1
        assert "is not in your global ranking" in str(messages[0])

    def test_other_user_cannot_remove_ranking(self, client, user, other_user, book):
        """Test that a user cannot remove another user's global ranking entry."""
        GlobalBookRanking.objects.create(user=user, book=book, position=1)

        client.force_login(other_user)
        url = reverse("global_ranking_entry", kwargs={"book_id": book.id})
        response = client.delete(url, follow=True)

        assert response.status_code == HTTPStatus.OK
        assert GlobalBookRanking.objects.filter(user=user, book=book).exists()
        messages = list(response.context["messages"])
        assert "is not in your global ranking" in str(messages[0])


# ============================================================================
# Global Ranking Cleanup on Club Delete Tests
# ============================================================================


@pytest.mark.django_db
class TestGlobalRankingCleanupOnClubDelete:
    """Tests for global ranking cleanup when a book club is deleted."""

    def test_club_delete_removes_orphaned_book_from_global_comparison(self, user, book_club, book, second_book):
        """Deleting a club removes global comparisons for orphaned books."""
        # Rate both books and create global comparison
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=8)
        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=7)
        GlobalBookComparison.objects.record_comparison(user, book, second_book)

        book_club.delete()

        assert GlobalBookComparison.objects.for_user(user).count() == 0

    def test_club_delete_preserves_book_rated_in_other_club(self, user, book_club, book, second_book):
        """Books rated in other clubs remain in global rankings."""
        other_club = BookClub.objects.create(name="Other Club")

        # Rate book in both clubs, second_book only in book_club
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=8)
        BookClubRating.objects.create(book_club=other_club, book=book, rated_by_user=user, rating=9)
        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=7)

        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalBookRanking.objects.create(user=user, book=second_book, position=2)

        book_club.delete()

        # book should remain, second_book should be removed
        assert GlobalBookRanking.objects.filter(user=user, book=book).exists()
        assert not GlobalBookRanking.objects.filter(user=user, book=second_book).exists()

    def test_club_delete_rebuilds_rankings(self, user, book_club, book, second_book):
        """Rankings are rebuilt after orphaned books are removed."""
        third_book = Book.objects.create(title="Third Book")
        other_club = BookClub.objects.create(name="Other Club")

        # book rated in other_club, second_book and third_book only in book_club
        BookClubRating.objects.create(book_club=other_club, book=book, rated_by_user=user, rating=9)
        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=8)
        BookClubRating.objects.create(book_club=book_club, book=third_book, rated_by_user=user, rating=7)

        # Create comparison: book > second_book > third_book
        GlobalBookComparison.objects.record_comparison(user, book, second_book)
        GlobalBookComparison.objects.record_comparison(user, second_book, third_book)
        GlobalBookRanking.objects.rebuild_from_comparisons(user)

        book_club.delete()

        # Only book should remain with position 1
        rankings = list(GlobalBookRanking.objects.filter(user=user))
        assert len(rankings) == 1
        assert rankings[0].book == book
        assert rankings[0].position == 1

    def test_club_delete_removes_orphaned_comparison_sessions(self, user, book_club, book):
        """Active global comparison sessions for orphaned books are deleted."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=8)
        GlobalComparisonSession.objects.create(user=user, book_to_rank=book, search_state={"low": 0, "high": 0})

        book_club.delete()

        assert not GlobalComparisonSession.objects.filter(user=user).exists()

    def test_club_delete_handles_empty_club(self, book_club):
        """Deleting a club with no ratings doesn't error."""
        book_club.delete()  # Should not raise

    def test_club_delete_handles_multiple_users(self, user, other_user, book_club, book):
        """Cleanup works correctly for multiple users in the club."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=8)
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=other_user, rating=7)
        GlobalBookRanking.objects.create(user=user, book=book, position=1)
        GlobalBookRanking.objects.create(user=other_user, book=book, position=1)

        book_club.delete()

        assert not GlobalBookRanking.objects.filter(user=user).exists()
        assert not GlobalBookRanking.objects.filter(user=other_user).exists()

    def test_club_delete_recompacts_positions_when_all_comparisons_removed(self, user, book_club):
        """Regression: surviving rankings get contiguous positions, not stale ones.

        Previously, rebuild_from_comparisons returned early whenever no
        comparisons survived the club deletion, leaving surviving ranking rows
        stranded at their old, now non-contiguous, positions.
        """
        other_club = BookClub.objects.create(name="Other Club")

        orphan_a = Book.objects.create(title="Orphan A")
        orphan_b = Book.objects.create(title="Orphan B")
        survivor_x = Book.objects.create(title="Survivor X")
        survivor_y = Book.objects.create(title="Survivor Y")

        # orphan_a/orphan_b are rated only in book_club; the survivors are also
        # rated in other_club, so they are not orphaned.
        BookClubRating.objects.create(book_club=book_club, book=orphan_a, rated_by_user=user, rating=9)
        BookClubRating.objects.create(book_club=book_club, book=orphan_b, rated_by_user=user, rating=8)
        BookClubRating.objects.create(book_club=book_club, book=survivor_x, rated_by_user=user, rating=7)
        BookClubRating.objects.create(book_club=book_club, book=survivor_y, rated_by_user=user, rating=6)
        BookClubRating.objects.create(book_club=other_club, book=survivor_x, rated_by_user=user, rating=7)
        BookClubRating.objects.create(book_club=other_club, book=survivor_y, rated_by_user=user, rating=6)

        # Every comparison involves an orphaned book, so all of them disappear.
        GlobalBookComparison.objects.record_comparison(user, orphan_a, survivor_x)
        GlobalBookComparison.objects.record_comparison(user, orphan_b, survivor_y)

        GlobalBookRanking.objects.create(user=user, book=orphan_a, position=1)
        GlobalBookRanking.objects.create(user=user, book=survivor_x, position=2)
        GlobalBookRanking.objects.create(user=user, book=orphan_b, position=3)
        GlobalBookRanking.objects.create(user=user, book=survivor_y, position=4)

        book_club.delete()

        assert GlobalBookComparison.objects.for_user(user).count() == 0
        rankings = GlobalBookRanking.objects.get_user_ranking(user)
        assert [r.book for r in rankings] == [survivor_x, survivor_y]
        assert [r.position for r in rankings] == [1, 2]

    def test_club_delete_keeps_book_whose_only_comparisons_were_against_orphaned_books(self, user, book_club):
        """Regression: a surviving book stays ranked even if all its comparisons were with orphaned books.

        Previously, rebuild_from_comparisons rebuilt the ranking purely from
        surviving comparisons, so a book with no surviving comparisons vanished
        from the ranking entirely -- even though it was still legitimately
        rated in another club.
        """
        other_club = BookClub.objects.create(name="Other Club")

        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")

        # A and B are orphaned; C is also rated in other_club, so it survives.
        BookClubRating.objects.create(book_club=book_club, book=book_a, rated_by_user=user, rating=9)
        BookClubRating.objects.create(book_club=book_club, book=book_b, rated_by_user=user, rating=8)
        BookClubRating.objects.create(book_club=book_club, book=book_c, rated_by_user=user, rating=7)
        BookClubRating.objects.create(book_club=other_club, book=book_c, rated_by_user=user, rating=7)

        # C's only comparisons are against the orphaned books.
        GlobalBookComparison.objects.record_comparison(user, book_a, book_c)
        GlobalBookComparison.objects.record_comparison(user, book_b, book_c)

        GlobalBookRanking.objects.create(user=user, book=book_a, position=1)
        GlobalBookRanking.objects.create(user=user, book=book_b, position=2)
        GlobalBookRanking.objects.create(user=user, book=book_c, position=3)

        book_club.delete()

        rankings = list(GlobalBookRanking.objects.filter(user=user))
        assert len(rankings) == 1
        assert rankings[0].book == book_c
        assert rankings[0].position == 1

    def test_club_delete_cancels_session_for_non_orphaned_book_and_compare_page_still_loads(
        self, client, user, book_club
    ):
        """Regression: a session for a surviving book is cancelled, not left with stale search bounds.

        Previously, only sessions for orphaned books were cancelled. A session
        in progress for a book that survives the deletion kept binary-search
        bounds indexing into the now-shorter ranking list, which raised
        IndexError on the next load of the global compare page.
        """
        other_club = BookClub.objects.create(name="Other Club")

        orphan = Book.objects.create(title="Orphan Book")
        survivor = Book.objects.create(title="Survivor Book")
        book_being_ranked = Book.objects.create(title="Book Being Ranked")

        BookClubRating.objects.create(book_club=book_club, book=orphan, rated_by_user=user, rating=9)
        BookClubRating.objects.create(book_club=book_club, book=survivor, rated_by_user=user, rating=8)
        BookClubRating.objects.create(book_club=other_club, book=survivor, rated_by_user=user, rating=8)

        GlobalBookRanking.objects.create(user=user, book=orphan, position=1)
        GlobalBookRanking.objects.create(user=user, book=survivor, position=2)

        session = GlobalComparisonSession.objects.create(
            user=user,
            book_to_rank=book_being_ranked,
            search_state={"low": 0, "high": 1},
        )

        client.force_login(user)
        book_club.delete()

        assert not GlobalComparisonSession.objects.filter(id=session.id).exists()

        response = client.get(reverse("global_comparison"))

        assert response.status_code == HTTPStatus.OK
