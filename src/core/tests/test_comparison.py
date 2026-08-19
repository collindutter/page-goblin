"""Tests for pairwise comparison ranking functionality."""

from http import HTTPStatus

import pytest
from django.db.models import Q
from django.urls import reverse

from core.models import Book, BookClubRating, BookComparison, BookRanking, ComparisonSession

# ============================================================================
# BookComparison Model Tests
# ============================================================================


@pytest.mark.smoke
class TestBookComparisonManager:
    """Tests for BookComparisonManager methods."""

    def test_record_comparison_creates_new(self, book_club, user, book, second_book):
        """Test that record_comparison creates a new comparison."""
        comparison, created = BookComparison.objects.record_comparison(
            user=user,
            book_club=book_club,
            winner=book,
            loser=second_book,
        )

        assert created is True
        assert comparison.winner == book
        assert comparison.loser == second_book
        assert comparison.user == user
        assert comparison.book_club == book_club

    def test_record_comparison_returns_existing_if_same(self, book_club, user, book, second_book):
        """Test that recording the same comparison returns existing without changes."""
        first, _ = BookComparison.objects.record_comparison(
            user=user, book_club=book_club, winner=book, loser=second_book
        )

        second, created = BookComparison.objects.record_comparison(
            user=user, book_club=book_club, winner=book, loser=second_book
        )

        assert created is False
        assert first.id == second.id

    def test_record_comparison_updates_if_reversed(self, book_club, user, book, second_book):
        """Test that recording reversed comparison updates existing."""
        first, _ = BookComparison.objects.record_comparison(
            user=user, book_club=book_club, winner=book, loser=second_book
        )

        # Reverse the comparison
        second, created = BookComparison.objects.record_comparison(
            user=user, book_club=book_club, winner=second_book, loser=book
        )

        assert created is False
        assert first.id == second.id
        second.refresh_from_db()
        assert second.winner == second_book
        assert second.loser == book

    def test_get_comparison_finds_either_direction(self, book_club, user, book, second_book):
        """Test that get_comparison finds comparison regardless of direction."""
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book, loser=second_book)

        # Should find it in original order
        found = BookComparison.objects.get_comparison(user, book_club, book, second_book)
        assert found is not None
        assert found.winner == book

        # Should also find it in reversed order
        found_reversed = BookComparison.objects.get_comparison(user, book_club, second_book, book)
        assert found_reversed is not None
        assert found_reversed.id == found.id

    def test_for_user_in_club_filters_correctly(self, book_club, user, other_user, book, second_book):
        """Test that for_user_in_club returns only user's comparisons in the club."""
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book, loser=second_book)

        user_comparisons = BookComparison.objects.for_user_in_club(user, book_club)
        other_comparisons = BookComparison.objects.for_user_in_club(other_user, book_club)

        assert user_comparisons.count() == 1
        assert other_comparisons.count() == 0


# ============================================================================
# BookRanking Model Tests
# ============================================================================


@pytest.mark.smoke
class TestBookRankingManager:
    """Tests for BookRankingManager methods."""

    def test_get_user_ranking_returns_ordered_list(self, book_club, user, book, second_book):
        """Test that get_user_ranking returns rankings ordered by position."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=2)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=1)

        rankings = BookRanking.objects.get_user_ranking(user, book_club)

        assert len(rankings) == 2
        assert rankings[0].position == 1
        assert rankings[0].book == second_book
        assert rankings[1].position == 2
        assert rankings[1].book == book

    def test_rebuild_from_comparisons_single_comparison(self, book_club, user, book, second_book):
        """Test rebuild_from_comparisons with a single comparison."""
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book, loser=second_book)

        rankings = BookRanking.objects.rebuild_from_comparisons(user, book_club)

        assert len(rankings) == 2
        assert rankings[0].book == book  # Winner should be first
        assert rankings[1].book == second_book

    def test_rebuild_from_comparisons_multiple_books(self, book_club, user):
        """Test rebuild_from_comparisons with multiple books and comparisons."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")

        # Comparison order: A beats B, B beats C, A beats C (transitive relationship)
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book_a, loser=book_b)
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book_b, loser=book_c)
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book_a, loser=book_c)

        rankings = BookRanking.objects.rebuild_from_comparisons(user, book_club)

        assert len(rankings) == 3
        assert rankings[0].book == book_a
        assert rankings[1].book == book_b
        assert rankings[2].book == book_c

    def test_rebuild_clears_existing_rankings(self, book_club, user, book, second_book):
        """Test that rebuild_from_comparisons clears existing rankings first."""
        # Create an old ranking
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        # Create comparison with reversed order
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=second_book, loser=book)

        rankings = BookRanking.objects.rebuild_from_comparisons(user, book_club)

        assert len(rankings) == 2
        assert rankings[0].book == second_book  # New winner should be first


@pytest.mark.smoke
class TestBookRankingManagerRemoveBook:
    """Tests for BookRankingManager.remove_book."""

    def test_removes_comparisons_and_ranking_row(self, book_club, user, book, second_book):
        """Test that removal deletes the book's comparisons and ranking entry."""
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book, loser=second_book)
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        BookRanking.objects.remove_book(user, book_club, book)

        assert not BookRanking.objects.filter(user=user, book_club=book_club, book=book).exists()
        assert not BookComparison.objects.filter(
            Q(winner=book) | Q(loser=book), user=user, book_club=book_club
        ).exists()

    def test_recompacts_remaining_positions_preserving_order(self, book_club, user):
        """Test removing a mid-list book from a ranking of 4 re-compacts without reshuffling.

        With four rows, a naive single-pass position decrement can transiently
        collide with the unique (book_club, user, position) constraint; this
        exercises that path.
        """
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")
        book_d = Book.objects.create(title="Book D")

        BookRanking.objects.create(user=user, book_club=book_club, book=book_a, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_b, position=2)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_c, position=3)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_d, position=4)

        result = BookRanking.objects.remove_book(user, book_club, book_b)

        assert result.cancelled_session_book_title is None
        rankings = BookRanking.objects.get_user_ranking(user, book_club)
        assert [r.book for r in rankings] == [book_a, book_c, book_d]
        assert [r.position for r in rankings] == [1, 2, 3]

    def test_removing_last_book_leaves_empty_ranking(self, book_club, user, book):
        """Test that removing the only ranked book leaves no stranded rows."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        result = BookRanking.objects.remove_book(user, book_club, book)

        assert result.cancelled_session_book_title is None
        assert BookRanking.objects.filter(user=user, book_club=book_club).count() == 0

    def test_removal_cancels_active_session_for_different_book(self, book_club, user):
        """Test that removal cancels an in-progress session ranking a different book."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")
        book_d = Book.objects.create(title="Book D")

        BookRanking.objects.create(user=user, book_club=book_club, book=book_a, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_b, position=2)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_c, position=3)

        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=book_d,
            search_state={"low": 0, "high": 2},
        )

        result = BookRanking.objects.remove_book(user, book_club, book_b)

        assert result.cancelled_session_book_title == "Book D"
        assert not ComparisonSession.objects.filter(id=session.id).exists()


@pytest.mark.smoke
class TestBookRankingManagerRemoveBooks:
    """Tests for BookRankingManager.remove_books."""

    def test_multi_book_removal_recompacts_positions(self, book_club, user):
        """Removing two mid-list books from five re-compacts survivors without colliding.

        With five rows, removing two in bulk and re-compacting in a naive
        single pass could transiently collide with the unique
        (book_club, user, position) constraint; this exercises that path.
        """
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")
        book_d = Book.objects.create(title="Book D")
        book_e = Book.objects.create(title="Book E")

        BookRanking.objects.create(user=user, book_club=book_club, book=book_a, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_b, position=2)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_c, position=3)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_d, position=4)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_e, position=5)

        result = BookRanking.objects.remove_books(user, book_club, [book_b, book_d])

        assert result.cancelled_session_book_title is None
        rankings = BookRanking.objects.get_user_ranking(user, book_club)
        assert [r.book for r in rankings] == [book_a, book_c, book_e]
        assert [r.position for r in rankings] == [1, 2, 3]

    def test_empty_books_is_safe_noop(self, book_club, user, book, second_book):
        """Test that removing an empty set of books touches neither rankings nor sessions."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 0},
        )

        result = BookRanking.objects.remove_books(user, book_club, [])

        assert result.cancelled_session_book_title is None
        assert BookRanking.objects.filter(user=user, book_club=book_club, book=book).exists()
        assert ComparisonSession.objects.filter(id=session.id).exists()


@pytest.mark.smoke
class TestBookRankingDerivedScore:
    """Tests for BookRanking.derived_score property."""

    def test_single_book_gets_max_score(self, book_club, user, book):
        """Test that a single book gets score of 10."""
        ranking = BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        assert ranking.derived_score == 10.0

    def test_first_of_two_gets_max_score(self, book_club, user, book, second_book):
        """Test that first of two books gets score of 10."""
        ranking1 = BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        assert ranking1.derived_score == 10.0

    def test_last_of_two_gets_min_score(self, book_club, user, book, second_book):
        """Test that last of two books gets score of 0."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        ranking2 = BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        assert ranking2.derived_score == 0.0

    def test_middle_book_gets_middle_score(self, book_club, user):
        """Test that middle book gets proportional score."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")

        BookRanking.objects.create(user=user, book_club=book_club, book=book_a, position=1)
        ranking_b = BookRanking.objects.create(user=user, book_club=book_club, book=book_b, position=2)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_c, position=3)

        # Middle of 3 = (3-2)/(3-1) * 10 = 0.5 * 10 = 5.0
        assert ranking_b.derived_score == 5.0


# ============================================================================
# ComparisonSession Model Tests
# ============================================================================


@pytest.mark.smoke
class TestComparisonSession:
    """Tests for ComparisonSession model."""

    def test_get_next_comparison_book_returns_middle(self, book_club, user, book, second_book):
        """Test that get_next_comparison_book returns middle book."""
        # Set up existing ranking
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        new_book = Book.objects.create(title="New Book")
        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=new_book,
            search_state={"low": 0, "high": 1},
        )

        next_book = session.get_next_comparison_book()

        # Mid of [0, 1] = 0, so should return position 1 book
        assert next_book == book

    def test_get_next_comparison_book_returns_none_when_complete(self, book_club, user, book):
        """Test that get_next_comparison_book returns None when search is complete."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        new_book = Book.objects.create(title="New Book")
        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=new_book,
            search_state={"low": 1, "high": 0},  # low > high means complete
        )

        next_book = session.get_next_comparison_book()

        assert next_book is None

    def test_get_next_comparison_book_returns_none_when_no_rankings(self, book_club, user):
        """Test that get_next_comparison_book returns None when no existing rankings."""
        new_book = Book.objects.create(title="New Book")
        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=new_book,
            search_state={},
        )

        next_book = session.get_next_comparison_book()

        assert next_book is None

    def test_record_result_narrows_search_when_new_preferred(self, book_club, user, book):
        """Test that record_result narrows search when new book preferred."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        new_book = Book.objects.create(title="New Book")
        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=new_book,
            search_state={"low": 0, "high": 0},
        )

        more_needed = session.record_result(preferred_new_book=True)

        assert more_needed is False
        session.refresh_from_db()
        assert session.search_state["high"] == -1  # Narrowed to before position 0

    def test_record_result_narrows_search_when_existing_preferred(self, book_club, user, book, second_book):
        """Test that record_result narrows search when existing book preferred."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        new_book = Book.objects.create(title="New Book")
        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=new_book,
            search_state={"low": 0, "high": 1},
        )

        more_needed = session.record_result(preferred_new_book=False)

        assert more_needed is True  # Still need to compare
        session.refresh_from_db()
        assert session.search_state["low"] == 1  # Narrowed to after position 0

    def test_get_final_position(self, book_club, user):
        """Test that get_final_position returns correct position."""
        new_book = Book.objects.create(title="New Book")
        session = ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=new_book,
            search_state={"low": 2, "high": 1},  # Search complete at position 2
        )

        position = session.get_final_position()

        assert position == 3


# ============================================================================
# Comparison View Tests
# ============================================================================


@pytest.mark.smoke
class TestComparisonView:
    """Tests for comparison_view."""

    def test_unauthenticated_redirects(self, client, book_club):
        """Test that unauthenticated users are redirected."""
        url = reverse("comparison", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_authenticated_member_can_access(self, client, user, book_club, membership):
        """Test that authenticated members can access comparison view."""
        client.force_login(user)
        url = reverse("comparison", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert "book_club" in response.context

    def test_shows_unranked_books(self, client, user, book_club, membership, book):
        """Test that view shows rated books that aren't ranked yet."""
        # Create a rating for the book
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4.0)

        client.force_login(user)
        url = reverse("comparison", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert book in response.context["unranked_books"]

    def test_current_book_shows_rate_first_when_not_rated(self, client, user, book_club, membership, book):
        """Test that current book shows 'Rate First' when user hasn't rated it."""
        book_club.current_book = book
        book_club.save()

        client.force_login(user)
        url = reverse("comparison", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["current_book"] == book
        assert response.context["current_book_rated"] is False
        assert "Rate First" in response.content.decode()

    def test_current_book_in_unranked_when_rated(self, client, user, book_club, membership, book):
        """Test that current book appears in unranked_books when rated."""
        book_club.current_book = book
        book_club.save()
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4.5)

        client.force_login(user)
        url = reverse("comparison", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert book in response.context["unranked_books"]
        assert response.context["current_book_rated"] is True

    def test_shows_active_comparison(self, client, user, book_club, membership, book, second_book):
        """Test that view shows active comparison when session exists."""
        # Create rankings and session
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 0},
        )

        client.force_login(user)
        url = reverse("comparison", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["comparison"] is not None
        assert response.context["comparison"]["book_a"] == second_book
        assert response.context["comparison"]["book_b"] == book

    def test_post_records_comparison(self, client, user, book_club, membership, book, second_book):
        """Test that POST records comparison and updates session."""
        # Create ranking and session
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 0},
        )

        client.force_login(user)
        url = reverse("comparison", kwargs={"book_club_id": book_club.id})

        response = client.post(url, {"winner": str(second_book.id), "loser": str(book.id)})

        # Should redirect after completion
        assert response.status_code in [HTTPStatus.OK, HTTPStatus.FOUND]

        # Comparison should be recorded
        comparison = BookComparison.objects.filter(user=user, book_club=book_club).first()
        assert comparison is not None, (
            f"BookComparison not created. "
            f"All comparisons: {list(BookComparison.objects.all().values_list('id', 'user_id', 'book_club_id'))}"
        )
        assert comparison.winner == second_book
        assert comparison.loser == book


@pytest.mark.smoke
class TestStartComparisonSessionView:
    """Tests for start_comparison_session_view."""

    def test_unauthenticated_redirects(self, client, book_club, book):
        """Test that unauthenticated users are redirected."""
        url = reverse("start_comparison", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.post(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_first_book_placed_directly(self, client, user, book_club, membership, book):
        """Test that first book is placed at position 1 without comparisons."""
        client.force_login(user)
        url = reverse("start_comparison", kwargs={"book_club_id": book_club.id, "book_id": book.id})

        response = client.post(url)

        assert response.status_code == HTTPStatus.FOUND
        ranking = BookRanking.objects.get(user=user, book_club=book_club, book=book)
        assert ranking.position == 1

    def test_creates_session_for_subsequent_books(self, client, user, book_club, membership, book, second_book):
        """Test that session is created for books after the first."""
        # First book already ranked
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        client.force_login(user)
        url = reverse("start_comparison", kwargs={"book_club_id": book_club.id, "book_id": second_book.id})

        response = client.post(url)

        assert response.status_code == HTTPStatus.FOUND
        session = ComparisonSession.objects.filter(user=user, book_club=book_club, book_to_rank=second_book).first()
        assert session is not None, "ComparisonSession not created"
        assert session.completed_at is None
        assert session.search_state == {"low": 0, "high": 0}

    def test_already_ranked_book_shows_message(self, client, user, book_club, membership, book):
        """Test that trying to rank already-ranked book shows info message."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        client.force_login(user)
        url = reverse("start_comparison", kwargs={"book_club_id": book_club.id, "book_id": book.id})

        response = client.post(url, follow=True)

        assert response.status_code == HTTPStatus.OK
        messages = list(response.context["messages"])
        assert len(messages) == 1
        assert "already in your ranking" in str(messages[0])


@pytest.mark.smoke
class TestUserRankingView:
    """Tests for user_ranking_view."""

    def test_unauthenticated_redirects(self, client, book_club):
        """Test that unauthenticated users are redirected."""
        url = reverse("user_ranking", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_authenticated_member_can_access(self, client, user, book_club, membership):
        """Test that authenticated members can access ranking view."""
        client.force_login(user)
        url = reverse("user_ranking", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert "rankings" in response.context

    def test_shows_user_rankings(self, client, user, book_club, membership, book, second_book):
        """Test that view shows user's rankings."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        client.force_login(user)
        url = reverse("user_ranking", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        rankings = response.context["rankings"]
        assert len(rankings) == 2
        assert rankings[0].book == book
        assert rankings[1].book == second_book

    def test_empty_when_no_rankings(self, client, user, book_club, membership):
        """Test that view handles empty rankings gracefully."""
        client.force_login(user)
        url = reverse("user_ranking", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert len(response.context["rankings"]) == 0


@pytest.mark.smoke
class TestRankingEntryView:
    """Tests for ranking_entry_view."""

    def test_unauthenticated_redirects(self, client, book_club, book):
        """Test that unauthenticated users are redirected."""
        url = reverse("ranking_entry", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.delete(url)

        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_removes_ranking_and_redirects_to_compare(self, client, user, book_club, membership, book):
        """Test that removal deletes the ranking and redirects to the compare page."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4.0)
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        client.force_login(user)
        url = reverse("ranking_entry", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.delete(url)

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("comparison", kwargs={"book_club_id": book_club.id})
        assert not BookRanking.objects.filter(user=user, book_club=book_club, book=book).exists()

    def test_removed_book_reappears_in_unranked_books(self, client, user, book_club, membership, book):
        """Test that the removed book shows back up in the compare page's unranked_books."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4.0)
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        client.force_login(user)
        delete_url = reverse("ranking_entry", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        client.delete(delete_url)

        comparison_url = reverse("comparison", kwargs={"book_club_id": book_club.id})
        response = client.get(comparison_url)

        assert response.status_code == HTTPStatus.OK
        assert book in response.context["unranked_books"]

    def test_round_trip_remove_then_rerank_lands_at_different_position(
        self, client, user, book_club, membership, book, second_book
    ):
        """Test that a removed book can be re-ranked and land somewhere new."""
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=3.0)
        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=5.0)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=2)

        client.force_login(user)
        delete_url = reverse("ranking_entry", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        client.delete(delete_url)

        # Re-rank, this time preferring `book` over `second_book`.
        start_url = reverse("start_comparison", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        client.post(start_url)

        comparison_url = reverse("comparison", kwargs={"book_club_id": book_club.id})
        response = client.post(comparison_url, {"winner": str(book.id), "loser": str(second_book.id)})
        assert response.status_code == HTTPStatus.FOUND

        ranking = BookRanking.objects.get(user=user, book_club=book_club, book=book)
        assert ranking.position == 1  # Originally position 2

    def test_removal_cancels_session_and_compare_page_still_loads(
        self, client, user, book_club, membership, second_book
    ):
        """Regression: removal cancels a different book's session without breaking the compare page."""
        book_a = Book.objects.create(title="Book A")
        book_b = Book.objects.create(title="Book B")
        book_c = Book.objects.create(title="Book C")

        BookRanking.objects.create(user=user, book_club=book_club, book=book_a, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_b, position=2)
        BookRanking.objects.create(user=user, book_club=book_club, book=book_c, position=3)

        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=4.0)
        ComparisonSession.objects.create(
            user=user,
            book_club=book_club,
            book_to_rank=second_book,
            search_state={"low": 0, "high": 2},
        )

        client.force_login(user)
        delete_url = reverse("ranking_entry", kwargs={"book_club_id": book_club.id, "book_id": book_b.id})
        response = client.delete(delete_url, follow=True)

        assert response.status_code == HTTPStatus.OK
        assert not ComparisonSession.objects.filter(user=user, book_club=book_club, book_to_rank=second_book).exists()
        info_messages = [str(m) for m in response.context["messages"]]
        assert any("cancelled" in m for m in info_messages)

        # A subsequent GET should not IndexError against the now-shrunk ranking list.
        comparison_url = reverse("comparison", kwargs={"book_club_id": book_club.id})
        get_response = client.get(comparison_url)
        assert get_response.status_code == HTTPStatus.OK

    def test_not_ranked_shows_info_message(self, client, user, book_club, membership, book):
        """Test that removing an unranked book shows an info message instead of 404."""
        client.force_login(user)
        url = reverse("ranking_entry", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.delete(url, follow=True)

        assert response.status_code == HTTPStatus.OK
        messages = list(response.context["messages"])
        assert len(messages) == 1
        assert "is not in your ranking" in str(messages[0])

    def test_other_user_cannot_remove_ranking(self, client, user, other_user, other_membership, book_club, book):
        """Test that a user cannot remove another user's ranking entry."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        client.force_login(other_user)
        url = reverse("ranking_entry", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.delete(url, follow=True)

        assert response.status_code == HTTPStatus.OK
        assert BookRanking.objects.filter(user=user, book_club=book_club, book=book).exists()
        messages = list(response.context["messages"])
        assert "is not in your ranking" in str(messages[0])
