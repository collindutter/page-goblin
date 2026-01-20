"""Tests for pairwise comparison ranking functionality."""

from http import HTTPStatus

import pytest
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

        assert len(rankings) == 2  # noqa: PLR2004
        assert rankings[0].position == 1
        assert rankings[0].book == second_book
        assert rankings[1].position == 2  # noqa: PLR2004
        assert rankings[1].book == book

    def test_rebuild_from_comparisons_single_comparison(self, book_club, user, book, second_book):
        """Test rebuild_from_comparisons with a single comparison."""
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book, loser=second_book)

        rankings = BookRanking.objects.rebuild_from_comparisons(user, book_club)

        assert len(rankings) == 2  # noqa: PLR2004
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

        assert len(rankings) == 3  # noqa: PLR2004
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

        assert len(rankings) == 2  # noqa: PLR2004
        assert rankings[0].book == second_book  # New winner should be first


@pytest.mark.smoke
class TestBookRankingDerivedScore:
    """Tests for BookRanking.derived_score property."""

    def test_single_book_gets_max_score(self, book_club, user, book):
        """Test that a single book gets score of 10."""
        ranking = BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)

        assert ranking.derived_score == 10.0  # noqa: PLR2004

    def test_first_of_two_gets_max_score(self, book_club, user, book, second_book):
        """Test that first of two books gets score of 10."""
        ranking1 = BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        assert ranking1.derived_score == 10.0  # noqa: PLR2004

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
        assert ranking_b.derived_score == 5.0  # noqa: PLR2004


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

        assert position == 3  # noqa: PLR2004 - low + 1 = 2 + 1 = 3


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

    def test_shows_active_comparison(  # noqa: PLR0913
        self, client, user, book_club, membership, book, second_book
    ):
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

    def test_post_records_comparison(  # noqa: PLR0913
        self, client, user, book_club, membership, book, second_book
    ):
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

    def test_creates_session_for_subsequent_books(  # noqa: PLR0913
        self, client, user, book_club, membership, book, second_book
    ):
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

    def test_shows_user_rankings(  # noqa: PLR0913
        self, client, user, book_club, membership, book, second_book
    ):
        """Test that view shows user's rankings."""
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        BookRanking.objects.create(user=user, book_club=book_club, book=second_book, position=2)

        client.force_login(user)
        url = reverse("user_ranking", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        rankings = response.context["rankings"]
        assert len(rankings) == 2  # noqa: PLR2004
        assert rankings[0].book == book
        assert rankings[1].book == second_book

    def test_empty_when_no_rankings(self, client, user, book_club, membership):
        """Test that view handles empty rankings gracefully."""
        client.force_login(user)
        url = reverse("user_ranking", kwargs={"book_club_id": book_club.id})

        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert len(response.context["rankings"]) == 0
