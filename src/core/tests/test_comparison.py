"""Tests for pairwise comparison ranking functionality."""

from __future__ import annotations

import itertools
import random
import time
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClubRating, BookComparison, BookRanking, ComparisonSession

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

# ============================================================================
# Topological Sort Test Helpers
# ============================================================================


def _reference_topological_sort(books: set[UUID], wins: dict[UUID, set[UUID]]) -> list[UUID]:
    """Reference port of the pre-fix, exponential-time topological sort.

    This is deliberately the *old*, broken algorithm (copying `visited` on
    every recursive branch) -- not a second implementation of the fix -- so
    the new O(V+E) `_topological_sort` can be checked against it for
    equivalence. Only safe to run against small graphs.
    """

    def count_transitive_wins(book: UUID, visited: frozenset[UUID]) -> int:
        if book in visited:
            return 0
        visited = visited | {book}
        direct_wins = wins.get(book, set())
        return len(direct_wins) + sum(count_transitive_wins(beaten, visited) for beaten in direct_wins)

    scores = {book: count_transitive_wins(book, frozenset()) for book in books}
    return sorted(books, key=lambda b: scores[b], reverse=True)


def _simulate_binary_search_comparisons(
    rng: random.Random,
    book_count: int,
    misclick_probability: float,
) -> list[tuple[int, int]]:
    """Simulate the comparisons a user would record ranking `book_count` books one at a time.

    Mirrors the production binary-search insertion flow (`ComparisonSession`)
    without touching the database. `true_rank` is the user's "real"
    preference; each new book is binary-searched into the provisional
    ranking against that preference, occasionally "misclicking" (recording
    the wrong winner) to produce contradictory data -- and therefore cycles
    -- in the win graph.

    Returns:
        (winner_index, loser_index) pairs, indices into `range(book_count)`.
    """
    order = list(range(book_count))
    rng.shuffle(order)
    true_rank = {book: rank for rank, book in enumerate(order)}

    comparisons: list[tuple[int, int]] = []
    ranking = [order[0]]
    for book in order[1:]:
        low, high = 0, len(ranking) - 1
        while low <= high:
            mid = (low + high) // 2
            other = ranking[mid]
            prefers_book = true_rank[book] < true_rank[other]
            if rng.random() < misclick_probability:
                prefers_book = not prefers_book
            winner, loser = (book, other) if prefers_book else (other, book)
            comparisons.append((winner, loser))
            if prefers_book:
                high = mid - 1
            else:
                low = mid + 1
        ranking.insert(low, book)
    return comparisons


def _place_book_via_binary_search(book_club, user, book, preferred_over) -> None:
    """Insert `book` into the user's ranking via the same flow `comparison_view` uses.

    `preferred_over(other_book)` decides whether `book` should beat
    `other_book` for each binary-search comparison.
    """
    ranking_count = BookRanking.objects.filter(user=user, book_club=book_club).count()
    if ranking_count == 0:
        BookRanking.objects.create(user=user, book_club=book_club, book=book, position=1)
        return

    session = ComparisonSession.objects.create(
        user=user,
        book_club=book_club,
        book_to_rank=book,
        search_state={"low": 0, "high": ranking_count - 1},
    )
    more_needed = True
    while more_needed:
        other = session.get_next_comparison_book()
        assert other is not None

        prefers_new = preferred_over(other)
        winner, loser = (book, other) if prefers_new else (other, book)
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=winner, loser=loser)
        more_needed = session.record_result(preferred_new_book=prefers_new)

    session.completed_at = timezone.now()
    session.save()
    BookRanking.objects.rebuild_from_comparisons(user, book_club)


def _rerank_via_view_flow(client, book_club, book, preferred_over) -> None:
    """Insert `book` by driving the real `comparison_view` via the test client (issue #466).

    Starts a session and then POSTs winner/loser to the comparison view,
    reading the *next* pair to submit from the view's own rendered context
    (`comparison["book_a"]` / `comparison["book_b"]`) exactly as the browser
    does -- so this exercises whichever ranking-insertion method
    `comparison_view` actually calls on completion, instead of reimplementing
    that logic in the test. The caller must already be logged in via
    `client.force_login`.
    """
    start_url = reverse("start_comparison", kwargs={"book_club_id": book_club.id, "book_id": book.id})
    client.post(start_url)

    comparison_url = reverse("comparison", kwargs={"book_club_id": book_club.id})
    response = client.get(comparison_url)
    comparison = response.context["comparison"]

    while comparison is not None:
        book_a = comparison["book_a"]  # The book being ranked
        other = comparison["book_b"]

        prefers_new = preferred_over(other)
        winner, loser = (book_a, other) if prefers_new else (other, book_a)
        response = client.post(comparison_url, {"winner": str(winner.id), "loser": str(loser.id)})
        if response.status_code == HTTPStatus.FOUND:
            return
        comparison = response.context["comparison"]


def _make_preference_fn(
    rng: random.Random,
    true_rank: dict[UUID, int],
    subject_rank: int,
    misclick_probability: float,
) -> Callable[[Book], bool]:
    """Build a `preferred_over` callback for a fixed subject rank, with misclick noise.

    Returns a callback that prefers the subject over `other` when the
    subject's true rank beats `other`'s, occasionally flipped to simulate a
    misclick -- matching the noise model in `_simulate_binary_search_comparisons`.
    """

    def prefers(other: Book) -> bool:
        prefers_subject = true_rank[other.id] > subject_rank
        if rng.random() < misclick_probability:
            prefers_subject = not prefers_subject
        return prefers_subject

    return prefers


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


# ============================================================================
# Topological Sort / Scoring Tests (regression coverage for #465)
# ============================================================================


@pytest.mark.smoke
class TestTopologicalSortEquivalence:
    """The O(V+E) rewrite must not reshuffle rankings the old exponential algorithm produced."""

    @pytest.mark.parametrize("misclick_probability", [0.0, 0.1])
    def test_matches_reference_exponential_implementation(self, book_club, user, misclick_probability):
        """Randomized win graphs (some with contradictions) rank identically to the old algorithm."""
        rng = random.Random(20260818)

        for trial in range(15):
            book_count = rng.randint(5, 12)
            books = [Book.objects.create(title=f"Trial {trial} Book {i}") for i in range(book_count)]
            index_comparisons = _simulate_binary_search_comparisons(rng, book_count, misclick_probability)

            wins: dict[UUID, set[UUID]] = {}
            all_book_ids: set[UUID] = set()
            for winner_index, loser_index in index_comparisons:
                winner, loser = books[winner_index], books[loser_index]
                BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=winner, loser=loser)
                wins.setdefault(winner.id, set()).add(loser.id)
                all_book_ids.update((winner.id, loser.id))

            expected_order = _reference_topological_sort(all_book_ids, wins)

            rankings = BookRanking.objects.rebuild_from_comparisons(user, book_club)
            actual_order = [ranking.book_id for ranking in rankings]

            assert actual_order == expected_order, f"trial {trial} (n={book_count}) diverged from the reference order"

            BookRanking.objects.filter(user=user, book_club=book_club).delete()
            BookComparison.objects.filter(user=user, book_club=book_club).delete()


@pytest.mark.smoke
class TestTopologicalSortCycleHandling:
    """Contradictory comparisons (A>B, B>C, C>A) must terminate and settle deterministically."""

    def test_cycle_terminates_deterministically_and_is_stable(self, book_club, user):
        """A three-way cycle produces the same order on every rebuild."""
        book_a = Book.objects.create(title="Cycle Book A")
        book_b = Book.objects.create(title="Cycle Book B")
        book_c = Book.objects.create(title="Cycle Book C")

        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book_a, loser=book_b)
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book_b, loser=book_c)
        BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=book_c, loser=book_a)

        first = [r.book_id for r in BookRanking.objects.rebuild_from_comparisons(user, book_club)]
        second = [r.book_id for r in BookRanking.objects.rebuild_from_comparisons(user, book_club)]
        third = [r.book_id for r in BookRanking.objects.rebuild_from_comparisons(user, book_club)]

        assert set(first) == {book_a.id, book_b.id, book_c.id}
        assert second == first
        assert third == first


@pytest.mark.smoke
class TestTopologicalSortPerformance:
    """Guards against a regression back to exponential-time scoring."""

    def test_rebuild_from_comparisons_50_books_is_fast(self, book_club, user):
        """A single rebuild over a realistically-built 50-book ranking finishes well under a second.

        The old exponential implementation could not finish 50 books at all
        (30 books already didn't finish in 30s), so this test genuinely
        locks in the fix rather than just asserting a generous bound.
        """
        rng = random.Random(20260818)
        books = [Book.objects.create(title=f"Perf Book {i}") for i in range(50)]
        target_order = books.copy()
        rng.shuffle(target_order)
        preferred_rank = {b.id: i for i, b in enumerate(target_order)}

        for book in books:
            _place_book_via_binary_search(
                book_club,
                user,
                book,
                preferred_over=lambda other, current=book: preferred_rank[current.id] < preferred_rank[other.id],
            )

        start = time.perf_counter()
        BookRanking.objects.rebuild_from_comparisons(user, book_club)
        elapsed = time.perf_counter() - start

        assert elapsed < 1.0, f"rebuild_from_comparisons took {elapsed:.3f}s for 50 books (expected well under 1s)"


@pytest.mark.smoke
class TestTopologicalSortLongChain:
    """Guards against recursion-depth blowups on the long chains binary-search insertion produces."""

    def test_long_chain_does_not_raise_recursion_error(self, book_club, user):
        """A 520-book straight chain rebuilds without a RecursionError, in chain order."""
        books = [Book.objects.create(title=f"Chain Book {i}") for i in range(520)]
        for winner, loser in itertools.pairwise(books):
            BookComparison.objects.record_comparison(user=user, book_club=book_club, winner=winner, loser=loser)

        rankings = BookRanking.objects.rebuild_from_comparisons(user, book_club)

        assert [r.book_id for r in rankings] == [b.id for b in books]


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
class TestBookRankingManagerInsertAtPosition:
    """Tests for BookRankingManager.insert_at_position (issue #466)."""

    def _make_ranking(self, book_club, user, count) -> list[Book]:
        books = [Book.objects.create(title=f"Insert Test Book {i}") for i in range(count)]
        for position, b in enumerate(books, start=1):
            BookRanking.objects.create(user=user, book_club=book_club, book=b, position=position)
        return books

    def test_insert_at_top(self, book_club, user):
        """Inserting at position 1 pushes every existing book down by one."""
        books = self._make_ranking(book_club, user, 5)
        new_book = Book.objects.create(title="New Top Book")

        created = BookRanking.objects.insert_at_position(user, book_club, new_book, 1)

        assert created.position == 1
        rankings = BookRanking.objects.get_user_ranking(user, book_club)
        assert [r.position for r in rankings] == [1, 2, 3, 4, 5, 6]
        assert [r.book for r in rankings] == [new_book, *books]

    def test_insert_in_middle(self, book_club, user):
        """Inserting in the middle of 5+ books shifts only later rows, preserving order.

        With five existing rows, a naive single-pass shift can transiently
        collide with the unique (book_club, user, position) constraint;
        this exercises that path.
        """
        books = self._make_ranking(book_club, user, 5)
        new_book = Book.objects.create(title="New Middle Book")

        created = BookRanking.objects.insert_at_position(user, book_club, new_book, 3)

        assert created.position == 3
        rankings = BookRanking.objects.get_user_ranking(user, book_club)
        assert [r.position for r in rankings] == [1, 2, 3, 4, 5, 6]
        expected = [books[0], books[1], new_book, books[2], books[3], books[4]]
        assert [r.book for r in rankings] == expected

    def test_insert_at_end(self, book_club, user):
        """Inserting one past the current last position appends without shifting anything."""
        books = self._make_ranking(book_club, user, 5)
        new_book = Book.objects.create(title="New Last Book")

        created = BookRanking.objects.insert_at_position(user, book_club, new_book, 6)

        assert created.position == 6
        rankings = BookRanking.objects.get_user_ranking(user, book_club)
        assert [r.position for r in rankings] == [1, 2, 3, 4, 5, 6]
        assert [r.book for r in rankings] == [*books, new_book]

    def test_clamps_zero_and_negative_positions_to_start(self, book_club, user):
        """Position 0 or negative clamps to 1, producing a valid contiguous ranking."""
        books = self._make_ranking(book_club, user, 3)

        zero_book = Book.objects.create(title="Zero Position Book")
        created_zero = BookRanking.objects.insert_at_position(user, book_club, zero_book, 0)
        assert created_zero.position == 1

        negative_book = Book.objects.create(title="Negative Position Book")
        created_negative = BookRanking.objects.insert_at_position(user, book_club, negative_book, -5)
        assert created_negative.position == 1

        rankings = BookRanking.objects.get_user_ranking(user, book_club)
        assert [r.position for r in rankings] == list(range(1, len(books) + 3))
        assert rankings[0].book == negative_book  # Most recently inserted at the clamped top
        assert rankings[1].book == zero_book

    def test_clamps_far_beyond_end_to_last_position(self, book_club, user):
        """A position far beyond the end clamps to n+1, producing a valid contiguous ranking."""
        books = self._make_ranking(book_club, user, 3)
        far_book = Book.objects.create(title="Far Beyond End Book")

        created = BookRanking.objects.insert_at_position(user, book_club, far_book, 1000)

        assert created.position == 4
        rankings = BookRanking.objects.get_user_ranking(user, book_club)
        assert [r.position for r in rankings] == [1, 2, 3, 4]
        assert [r.book for r in rankings] == [*books, far_book]

    def test_insert_into_empty_ranking(self, book_club, user, book):
        """Inserting into an empty ranking clamps to position 1."""
        created = BookRanking.objects.insert_at_position(user, book_club, book, 5)

        assert created.position == 1
        assert BookRanking.objects.get_user_ranking(user, book_club) == [created]


@pytest.mark.smoke
class TestComparisonCompletionPreservesUntouchedOrder:
    """Regression coverage for #466.

    Completing a ranking via `ComparisonSession` used to discard the searched
    position and call `rebuild_from_comparisons`, which re-derives the whole
    ranking from the comparison graph and could silently move books the user
    never touched (measured at ~12.5% of re-ranks). The completion path now
    inserts the ranked book directly at `get_final_position()` via
    `insert_at_position`, which cannot touch any row outside the shift range.
    """

    @pytest.mark.parametrize("book_count", [10, 20, 26])
    @pytest.mark.parametrize("misclick_probability", [0.0, 0.05, 0.1, 0.2])
    def test_remove_and_rerank_never_reorders_other_books(
        self, client, book_club, user, book_count, misclick_probability
    ):
        """Removing a book and re-ranking it through the real view leaves all others in place."""
        rng = random.Random(round(466_000 + book_count * 100 + misclick_probability * 1000))
        client.force_login(user)

        for trial in range(3):
            books = [
                Book.objects.create(title=f"Regression n={book_count} p={misclick_probability} t={trial} b={i}")
                for i in range(book_count)
            ]

            # Build the initial ranking through the binary-search flow so
            # comparison history is realistic (dense, occasionally contradictory),
            # matching how a live ranking actually accumulates comparisons. This
            # setup step is not what's under test, so it uses the model-level
            # helper rather than the view, for speed.
            target_order = books.copy()
            rng.shuffle(target_order)
            true_rank = {b.id: i for i, b in enumerate(target_order)}

            for b in target_order:
                _place_book_via_binary_search(
                    book_club,
                    user,
                    b,
                    preferred_over=_make_preference_fn(rng, true_rank, true_rank[b.id], misclick_probability),
                )

            before = BookRanking.objects.get_user_ranking(user, book_club)
            target = rng.choice(books)
            expected_others = [r.book for r in before if r.book_id != target.id]

            BookRanking.objects.remove_book(user, book_club, target)

            # This is the step under test: re-rank `target` by driving the real
            # comparison_view via the test client, exactly as a browser would.
            _rerank_via_view_flow(
                client,
                book_club,
                target,
                preferred_over=_make_preference_fn(rng, true_rank, true_rank[target.id], misclick_probability),
            )

            after = BookRanking.objects.get_user_ranking(user, book_club)
            after_others = [r.book for r in after if r.book_id != target.id]

            assert after_others == expected_others, (
                f"n={book_count} p={misclick_probability} trial={trial}: "
                "relative order of untouched books changed after re-ranking"
            )

            BookRanking.objects.filter(user=user, book_club=book_club).delete()
            BookComparison.objects.filter(user=user, book_club=book_club).delete()
            ComparisonSession.objects.filter(user=user, book_club=book_club).delete()


@pytest.mark.smoke
class TestComparisonCompletionPlacement:
    """Placement correctness for the insert_at_position completion path, driven via the real view."""

    def test_book_preferred_over_everything_lands_first(self, client, book_club, user):
        """A book that beats every existing book in comparisons lands at position 1."""
        books = [Book.objects.create(title=f"Placement Existing {i}") for i in range(5)]
        for position, b in enumerate(books, start=1):
            BookRanking.objects.create(user=user, book_club=book_club, book=b, position=position)

        new_book = Book.objects.create(title="Always Wins")
        client.force_login(user)
        _rerank_via_view_flow(client, book_club, new_book, preferred_over=lambda _other: True)

        ranking = BookRanking.objects.get(user=user, book_club=book_club, book=new_book)
        assert ranking.position == 1

    def test_book_that_loses_to_everything_lands_last(self, client, book_club, user):
        """A book that loses every comparison lands at the last position."""
        books = [Book.objects.create(title=f"Placement Existing {i}") for i in range(5)]
        for position, b in enumerate(books, start=1):
            BookRanking.objects.create(user=user, book_club=book_club, book=b, position=position)

        new_book = Book.objects.create(title="Always Loses")
        client.force_login(user)
        _rerank_via_view_flow(client, book_club, new_book, preferred_over=lambda _other: False)

        ranking = BookRanking.objects.get(user=user, book_club=book_club, book=new_book)
        assert ranking.position == len(books) + 1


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
