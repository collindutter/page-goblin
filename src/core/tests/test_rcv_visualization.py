"""Tests for RCV (Ranked Choice Voting) visualization functionality."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClubPoll, BookClubPollOption, User

UserModel = get_user_model()

EXPECTED_TOTAL_BALLOTS_THREE = 3
EXPECTED_TOTAL_BALLOTS_FIVE = 5
MIN_ROUNDS_FOR_ELIMINATION = 2
# Borda points for 4-book poll: 1st=4, 2nd=3, 3rd=2, 4th=1
EXPECTED_BORDA_POINTS_WINNER = 10  # 4 + 3 + 3 (1st + two 2nd places)
EXPECTED_BORDA_POINTS_SECOND = 7  # 4 + 3 (1st + one 2nd place)
EXPECTED_MULTI_ROUND_COUNT = 2
EXPECTED_STANDARD_LEADER_VOTES = 2
EXPECTED_THREE_ROUND_COUNT = 3
EXPECTED_THREE_ROUND_TOTAL_BALLOTS = 9
EXPECTED_THREE_ROUND_EXHAUSTED_BALLOTS = 2
EXPECTED_THREE_ROUND_FINAL_VOTES = 7
EXPECTED_THREE_ROUND_FINAL_PERCENTAGE = 100.0
EXPECTED_CENTER_SQUEEZE_ROUND1_B_VOTES = 3
EXPECTED_CENTER_SQUEEZE_FINAL_B_VOTES = 5


@pytest.fixture
def active_rcv_poll(book_club, user):
    """An active ranked-choice poll for testing RCV rounds (can be closed after voting)."""
    poll = BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() - timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Active RCV Poll",
    )
    # Set status to ACTIVE so voting is allowed
    poll.status = BookClubPoll.Status.ACTIVE
    poll.save()
    return poll


@pytest.fixture
def books_for_poll():
    """Create 4 books for poll options."""
    return [Book.objects.create(title=f"Book {i}", author=f"Author {i}") for i in range(1, 5)]


@pytest.fixture
def poll_with_four_options(active_rcv_poll, books_for_poll, user):
    """An active poll with 4 book options (can be closed after adding votes)."""
    for i, book in enumerate(books_for_poll):
        BookClubPollOption.objects.create(
            poll=active_rcv_poll,
            book=book,
            option_index=i + 1,
            added_by_user=user,
        )
    return active_rcv_poll


@pytest.fixture
def two_books_for_poll():
    """Create 2 books for poll options (for clean, deterministic tie-break scenarios)."""
    return [Book.objects.create(title=f"Tie Book {i}", author=f"Author {i}") for i in range(1, 3)]


@pytest.fixture
def poll_with_two_options(active_rcv_poll, two_books_for_poll, user):
    """An active poll with 2 book options, for tie-break-only scenarios."""
    for i, book in enumerate(two_books_for_poll):
        BookClubPollOption.objects.create(
            poll=active_rcv_poll,
            book=book,
            option_index=i + 1,
            added_by_user=user,
        )
    return active_rcv_poll


@pytest.fixture
def three_books_for_poll():
    """Create 3 books for poll options (for deterministic multi-round scenarios)."""
    return [Book.objects.create(title=f"Three-Way Book {i}", author=f"Author {i}") for i in range(1, 4)]


@pytest.fixture
def poll_with_three_options(active_rcv_poll, three_books_for_poll, user):
    """An active poll with 3 book options, for deterministic multi-round scenarios."""
    for i, book in enumerate(three_books_for_poll):
        BookClubPollOption.objects.create(
            poll=active_rcv_poll,
            book=book,
            option_index=i + 1,
            added_by_user=user,
        )
    return active_rcv_poll


def _close_poll(poll: BookClubPoll) -> None:
    """Close a poll by setting its status to CLOSED."""
    poll.status = BookClubPoll.Status.CLOSED
    poll.poll_closes_at = timezone.now() - timedelta(hours=1)
    poll.save()


def _create_test_user(username: str, poll: BookClubPoll, admin_user: User) -> User:
    """Helper to create a test user and add them to the poll's book club."""
    new_user = UserModel.objects.create_user(
        username=username,
        email=f"{username}@test.com",
        password="pass",
    )
    poll.book_club.add_member(new_user, added_by_user=admin_user)
    return new_user


def _create_additional_users(poll: BookClubPoll, admin_user: User, count: int) -> list[User]:
    """Create multiple test users and add them to the poll's book club."""
    return [_create_test_user(f"user{i}", poll, admin_user) for i in range(3, 3 + count)]


def _cast_three_round_exhaustion_votes(
    poll: BookClubPoll,
    option_a: BookClubPollOption,
    option_b: BookClubPollOption,
    option_c: BookClubPollOption,
    user: User,
    other_user: User,
) -> None:
    """Cast 9 ballots producing a deterministic, non-tied 3-round RCV outcome.

    Round 1: A=4, B=3, C=2 first-choice votes (no majority) -> C is eliminated. C's 2
    voters ranked only C, so they're exhausted rather than transferring.
    Round 2: only A and B remain. A=4, B=3 (the 2 exhausted ballots don't count) - still
    no majority of the 9 total ballots -> B is eliminated. B's 3 voters ranked A second,
    so they transfer to A.
    Round 3: only A remains, so it's declared the winner automatically. Its active-vote
    count (7) is every ballot that ever ranked A at all: the 4 direct A voters plus the 3
    transferred former-B voters. The 2 C-only voters never ranked A, so they stay
    exhausted - giving a final round whose active-vote total (7) differs from both the
    total ballots (9) and from round 1's tallies.
    """
    users = [user, other_user, *_create_additional_users(poll, user, 7)]
    for voter in users[0:4]:
        poll.votes.create_vote(poll, voter, {option_a.id: 1})
    for voter in users[4:7]:
        poll.votes.create_vote(poll, voter, {option_b.id: 1, option_a.id: 2})
    for voter in users[7:9]:
        poll.votes.create_vote(poll, voter, {option_c.id: 1})


@pytest.mark.django_db
class TestCalculateRankedChoiceRounds:
    """Tests for BookClubPoll.calculate_ranked_choice_rounds()."""

    def test_no_votes_returns_none(self, poll_with_four_options):
        """Test that a poll with no votes returns None."""
        _close_poll(poll_with_four_options)
        result = poll_with_four_options.calculate_ranked_choice_rounds()
        assert result is None

    def test_majority_first_round(self, poll_with_four_options, user, other_user, other_membership):
        """Test when one option gets majority in first round."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        # Create 3 users total, 2 vote for option 1
        third_user = _create_test_user("third", poll, user)

        # User and other_user vote for option 1, third_user votes for option 2
        poll.votes.create_vote(poll, user, {options[0].id: 1, options[1].id: 2})
        poll.votes.create_vote(poll, other_user, {options[0].id: 1, options[2].id: 2})
        poll.votes.create_vote(poll, third_user, {options[1].id: 1, options[0].id: 2})

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        assert result.winner_option_id == options[0].id
        assert result.total_ballots == EXPECTED_TOTAL_BALLOTS_THREE
        assert len(result.rounds) == 1  # Winner found in round 1
        assert result.rounds[0].winner_option_id == options[0].id

    def test_elimination_and_transfer(self, poll_with_four_options, user, other_user, other_membership):
        """Test vote transfer after elimination."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        # Create additional users (5 total)
        users = [user, other_user, *_create_additional_users(poll, user, 3)]

        # 5 voters, need >2.5 (3+) to win
        poll.votes.create_vote(poll, users[0], {options[0].id: 1, options[1].id: 2})
        poll.votes.create_vote(poll, users[1], {options[0].id: 1, options[2].id: 2})
        poll.votes.create_vote(poll, users[2], {options[1].id: 1, options[0].id: 2})
        poll.votes.create_vote(poll, users[3], {options[1].id: 1, options[2].id: 2})
        poll.votes.create_vote(poll, users[4], {options[2].id: 1, options[0].id: 2, options[1].id: 3})

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        assert result.total_ballots == EXPECTED_TOTAL_BALLOTS_FIVE
        assert len(result.rounds) >= MIN_ROUNDS_FOR_ELIMINATION

        first_round = result.rounds[0]
        assert first_round.eliminated_option_id is not None or first_round.winner_option_id is not None

    def test_exhausted_ballots(self, poll_with_four_options, user, other_user, other_membership):
        """Test tracking of exhausted ballots."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        third_user = _create_test_user("third", poll, user)

        # User only ranks option 4 (which will likely be eliminated)
        poll.votes.create_vote(poll, user, {options[3].id: 1})
        poll.votes.create_vote(poll, other_user, {options[0].id: 1, options[1].id: 2})
        poll.votes.create_vote(poll, third_user, {options[0].id: 1, options[1].id: 2})

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        assert result.exhausted_ballots >= 0

    def test_tie_break_elimination(self, poll_with_four_options, user, other_user, other_membership):
        """Test tie-breaker resolves ties and produces a winner."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        poll.votes.create_vote(poll, user, {options[0].id: 1, options[2].id: 2})
        poll.votes.create_vote(poll, other_user, {options[1].id: 1, options[3].id: 2})

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        assert result.winner_option_id is not None

    def test_borda_points_breaks_final_tie(self, poll_with_four_options, user, other_user, other_membership):
        """Test that Borda points break tie when all options have equal first-choice votes."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        # Create additional users
        users = [user, other_user, *_create_additional_users(poll, user, 2)]

        # Set up votes where all 4 options get 1 first-choice vote each (RCV tie)
        # But option[1] gets more 2nd-choice votes -> higher Borda points
        # With 4 books: 1st = 4 pts, 2nd = 3 pts, 3rd = 2 pts, 4th = 1 pt
        poll.votes.create_vote(poll, users[0], {options[0].id: 1})  # opt0: 4pts
        poll.votes.create_vote(poll, users[1], {options[1].id: 1, options[0].id: 2})  # opt1: 4pts, opt0: +3pts
        poll.votes.create_vote(poll, users[2], {options[2].id: 1, options[1].id: 2})  # opt2: 4pts, opt1: +3pts
        poll.votes.create_vote(poll, users[3], {options[3].id: 1, options[1].id: 2})  # opt3: 4pts, opt1: +3pts

        # opt0: 4 + 3 = 7 points
        # opt1: 4 + 3 + 3 = 10 points <- should win
        # opt2: 4 points
        # opt3: 4 points

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        # opt1 wins via Borda points (highest total points)
        assert result.winner_option_id == options[1].id

        final_round = result.rounds[-1]
        assert final_round.is_tie_break is True
        assert final_round.borda_points is not None
        assert final_round.borda_points.tiebreaker_used is True
        # Verify points are recorded correctly
        assert final_round.borda_points.option_points[options[1].id] == EXPECTED_BORDA_POINTS_WINNER
        assert final_round.borda_points.option_points[options[0].id] == EXPECTED_BORDA_POINTS_SECOND

    def test_borda_points_tied_falls_back_to_option_index(
        self, poll_with_four_options, user, other_user, other_membership
    ):
        """Test that when Borda points are also tied, option_index is used as fallback."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        # Create additional users
        users = [user, other_user, *_create_additional_users(poll, user, 2)]

        # Set up votes where all 4 options have equal first-choice votes AND equal points
        # Each option gets exactly 1 first-choice vote and no other rankings
        poll.votes.create_vote(poll, users[0], {options[0].id: 1})
        poll.votes.create_vote(poll, users[1], {options[1].id: 1})
        poll.votes.create_vote(poll, users[2], {options[2].id: 1})
        poll.votes.create_vote(poll, users[3], {options[3].id: 1})

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        # options[0] has the lowest option_index, so should win when points are also tied
        assert result.winner_option_id == options[0].id

        final_round = result.rounds[-1]
        assert final_round.is_tie_break is True
        assert final_round.borda_points is not None
        # tiebreaker_used should be False since we fell back to option_index
        assert final_round.borda_points.tiebreaker_used is False

    def test_borda_points_breaks_elimination_tie(self, poll_with_four_options, user, other_user, other_membership):
        """Test that Borda points break tie when deciding which option to eliminate."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        # Create additional users (5 total)
        users = [user, other_user, *_create_additional_users(poll, user, 3)]

        # Set up votes where options[2] and options[3] are tied for lowest first-choice votes
        # but options[3] has fewer total points, so should be eliminated
        # With 4 books: 1st = 4 pts, 2nd = 3 pts
        poll.votes.create_vote(poll, users[0], {options[0].id: 1})  # opt0: 4pts
        poll.votes.create_vote(poll, users[1], {options[0].id: 1})  # opt0: 4pts
        poll.votes.create_vote(poll, users[2], {options[1].id: 1})  # opt1: 4pts
        poll.votes.create_vote(poll, users[3], {options[2].id: 1, options[3].id: 2})  # opt2: 4pts, opt3: 3pts
        poll.votes.create_vote(poll, users[4], {options[3].id: 1, options[2].id: 2})  # opt3: 4pts, opt2: 3pts

        # First choice votes: opt0: 2, opt1: 1, opt2: 1, opt3: 1
        # opt1, opt2, opt3 are tied for lowest (1 vote each) - not all options tied
        # Borda points for tied options only: opt1: 4, opt2: 4+3=7, opt3: 4+3=7
        # opt1 has lowest points (4), so opt1 should be eliminated

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        # Find round where elimination tie-break occurred
        elimination_rounds = [r for r in result.rounds if r.eliminated_option_id and r.is_tie_break]
        assert len(elimination_rounds) >= 1

        # Check first elimination tie-break
        first_elimination_tiebreak = elimination_rounds[0]
        assert first_elimination_tiebreak.borda_points is not None
        # opt1 should be eliminated (lowest points among tied options)
        assert first_elimination_tiebreak.eliminated_option_id == options[1].id
        assert first_elimination_tiebreak.borda_points.tiebreaker_used is True


@pytest.mark.django_db
class TestRCVRoundDataStructure:
    """Tests for RCV round result data structure."""

    def test_round_result_fields(self, poll_with_four_options, user, other_user, other_membership):
        """Test that round results contain expected fields."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        poll.votes.create_vote(poll, user, {options[0].id: 1})
        poll.votes.create_vote(poll, other_user, {options[0].id: 1})

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()
        assert result is not None

        round_result = result.rounds[0]

        assert hasattr(round_result, "round_number")
        assert hasattr(round_result, "vote_counts")
        assert hasattr(round_result, "total_active_votes")
        assert hasattr(round_result, "majority_threshold")
        assert hasattr(round_result, "eliminated_option_id")
        assert hasattr(round_result, "winner_option_id")
        assert hasattr(round_result, "transfers")
        assert hasattr(round_result, "is_tie_break")
        assert hasattr(round_result, "borda_points")

        assert isinstance(round_result.vote_counts, dict)
        assert isinstance(round_result.transfers, list)

    def test_transfer_fields(self, poll_with_four_options, user, other_user, other_membership):
        """Test that transfer objects contain expected fields when elimination occurs."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        third_user = _create_test_user("third", poll, user)

        poll.votes.create_vote(poll, user, {options[0].id: 1})
        poll.votes.create_vote(poll, other_user, {options[1].id: 1})
        poll.votes.create_vote(poll, third_user, {options[3].id: 1, options[0].id: 2})

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()
        assert result is not None

        rounds_with_transfers = [r for r in result.rounds if r.transfers]

        if rounds_with_transfers:
            transfer = rounds_with_transfers[0].transfers[0]
            assert hasattr(transfer, "from_option_id")
            assert hasattr(transfer, "to_option_id")
            assert hasattr(transfer, "vote_count")
            assert hasattr(transfer, "voter_ids")


@pytest.mark.django_db
class TestPollDetailViewRCVData:
    """Tests for RCV data in poll detail view context."""

    def test_rcv_data_in_context_for_closed_rcv_poll(
        self, client, user, book_club, poll_with_four_options, other_membership
    ):
        """Test that rcv_rounds_data appears in context for closed RCV polls."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        users = [user, *_create_additional_users(poll, user, 4)]

        poll.votes.create_vote(poll, users[0], {options[0].id: 1, options[1].id: 2})
        poll.votes.create_vote(poll, users[1], {options[0].id: 1, options[2].id: 2})
        poll.votes.create_vote(poll, users[2], {options[1].id: 1, options[0].id: 2})
        poll.votes.create_vote(poll, users[3], {options[1].id: 1, options[2].id: 2})
        poll.votes.create_vote(poll, users[4], {options[2].id: 1, options[0].id: 2})

        _close_poll(poll)

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert "rcv_rounds_data" in response.context
        rcv_data = response.context["rcv_rounds_data"]
        assert rcv_data is not None
        assert "rounds" in rcv_data
        assert "total_ballots" in rcv_data
        assert "total_rounds" in rcv_data

    def test_no_rcv_data_for_standard_poll(self, client, user, book_club):
        """Test that standard polls don't get rcv_rounds_data."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(days=2),
            poll_closes_at=timezone.now() - timedelta(hours=1),
            title="Standard Poll",
        )
        book = Book.objects.create(title="Test Book", author="Test Author")
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context.get("rcv_rounds_data") is None

    def test_no_rcv_data_for_active_poll(self, client, user, book_club):
        """Test that active polls don't get rcv_rounds_data.

        This poll gets a real vote cast on it while still open, so
        `calculate_ranked_choice_rounds()` would return real data if it were called -
        without a vote, that call would return None anyway on account of having no votes,
        and this test wouldn't be exercising the `is_closed()` guard in
        `_get_rcv_result_and_rounds_data` at all.
        """
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Active RCV Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save()
        book = Book.objects.create(title="Test Book", author="Test Author")
        option = BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)
        poll.votes.create_vote(poll, user, {option.id: 1})

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context.get("rcv_rounds_data") is None


@pytest.mark.django_db
class TestOptionStatsRCVOrdering:
    """Regression tests for issue #463: option_stats must sort by RCV finishing order.

    Sorting by first-choice votes is wrong for RCV, because first-choice votes don't
    determine the winner - the winner can lose on first choices and still win the runoff,
    and a tie on first-choice votes says nothing about who the tie-break actually picked.
    """

    def test_winner_is_first_despite_tied_first_choice_votes(
        self, client, user, other_user, book_club, poll_with_two_options, other_membership
    ):
        """A first-choice tie must not put the non-winner on top of the results table.

        The old sort was `(-first_choice_votes, option_index)`, so a tie on first-choice
        votes fell back to option_index - independent of who the RCV algorithm (with its
        Borda tiebreak) actually declared the winner. These ballots tie the two options
        2-2 on first choice, but Borda points make the HIGHER-option_index book the
        winner; the old sort would have put the lower-index loser in row 1 instead.
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_two_options
        option_a, option_b = list(poll.options.order_by("option_index"))

        third_user = _create_test_user("third", poll, user)
        fourth_user = _create_test_user("fourth", poll, user)

        # First-choice votes: option_a=2 (user, other_user), option_b=2 (third, fourth) -
        # a straight tie, so round 1 goes to the "all remaining tied" Borda tiebreak.
        poll.votes.create_vote(poll, user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, other_user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, third_user, {option_b.id: 1, option_a.id: 2})
        poll.votes.create_vote(poll, fourth_user, {option_b.id: 1})

        # With 2 options in the poll, Borda points are 2 for a 1st choice and 1 for a 2nd
        # choice. That gives option_a 5 total points and option_b 6, so option_b wins the
        # tie despite the tied first-choice counts.
        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.winner_option_id == option_b.id
        assert rcv_result.rounds[0].is_tie_break is True

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        option_stats = response.context["option_stats"]
        assert option_stats[0]["option"].id == option_b.id
        assert option_stats[0]["is_winner"] is True
        assert option_stats[1]["option"].id == option_a.id
        assert option_stats[1]["is_winner"] is False

    def test_multi_round_finishing_order_sorts_earliest_eliminated_last(
        self, client, user, other_user, book_club, poll_with_three_options, other_membership
    ):
        """The earliest-eliminated option must sort last, not by option_index or elimination order.

        `_calculate_rcv_finishing_order` places the winner first, then everyone else in
        REVERSE elimination order. Deleting the `reversed()` call there would put the
        round-1-eliminated option ahead of the round-2-eliminated one. This scenario
        eliminates a different option in each of two rounds before the third option wins
        outright, so forward vs. reverse elimination order produce different, non-tied
        row orders - unlike a 2-option poll, where winner + one loser can't distinguish
        the two.
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_three_options
        option_a, option_b, option_c = list(poll.options.order_by("option_index"))
        _cast_three_round_exhaustion_votes(poll, option_a, option_b, option_c, user, other_user)

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.winner_option_id == option_a.id
        assert len(rcv_result.rounds) == EXPECTED_THREE_ROUND_COUNT
        assert rcv_result.rounds[0].eliminated_option_id == option_c.id
        assert rcv_result.rounds[1].eliminated_option_id == option_b.id

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        option_stats = response.context["option_stats"]
        assert option_stats[0]["option"].id == option_a.id
        assert option_stats[0]["is_winner"] is True
        # option_b was eliminated in round 2 (last eliminated) - finishes 2nd.
        assert option_stats[1]["option"].id == option_b.id
        # option_c was eliminated in round 1 (eliminated earliest) - finishes last.
        assert option_stats[2]["option"].id == option_c.id

    def test_runner_up_outranks_an_earlier_eliminated_option(
        self, client, user, other_user, book_club, poll_with_three_options, other_membership
    ):
        """An option still standing when the poll was decided must outrank eliminated ones.

        The runner-up is never eliminated and never wins, so it has no elimination round
        to sort by. Placing only the winner and the eliminated options leaves it to fall
        into the "unknown, sort last" bucket - which put a book that survived to the
        final round BELOW one knocked out in round 1.

        Center-squeeze ballots: option_c is eliminated in round 1, option_b wins round 2,
        and option_a survives to the end without winning. Correct order is b, a, c.
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_three_options
        option_a, option_b, option_c = list(poll.options.order_by("option_index"))

        users = [user, other_user, *_create_additional_users(poll, user, 7)]
        for voter in users[0:4]:
            poll.votes.create_vote(poll, voter, {option_a.id: 1, option_c.id: 2})
        for voter in users[4:7]:
            poll.votes.create_vote(poll, voter, {option_b.id: 1, option_a.id: 2})
        for voter in users[7:9]:
            poll.votes.create_vote(poll, voter, {option_c.id: 1, option_b.id: 2})

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.winner_option_id == option_b.id
        assert rcv_result.rounds[0].eliminated_option_id == option_c.id
        # option_a is the runner-up: in the deciding round, but never eliminated.
        assert option_a.id in rcv_result.rounds[-1].vote_counts
        assert option_a.id != rcv_result.winner_option_id

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        option_stats = response.context["option_stats"]
        assert option_stats[0]["option"].id == option_b.id
        assert option_stats[1]["option"].id == option_a.id
        assert option_stats[2]["option"].id == option_c.id
        # The runner-up shows a real tally; the eliminated option shows none.
        assert option_stats[1]["final_votes"] is not None
        assert option_stats[2]["final_votes"] is None

    def test_final_votes_reflect_final_round_not_first_round(
        self, client, user, other_user, book_club, poll_with_three_options, other_membership
    ):
        """final_votes must come from the final round's tally, not round 1's.

        Center-squeeze scenario (same ballots as
        TestWinnerRationale.test_multi_round_win_names_the_deciding_round): option_b
        trails in round 1 with 3 votes but picks up option_c's transferred votes and wins
        round 2 outright with 5. Reading `rounds[0]` instead of `rounds[-1]` would report
        the wrong, round-1 number here.
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_three_options
        option_a, option_b, option_c = list(poll.options.order_by("option_index"))

        users = [user, other_user, *_create_additional_users(poll, user, 7)]
        for voter in users[0:4]:
            poll.votes.create_vote(poll, voter, {option_a.id: 1, option_c.id: 2})
        for voter in users[4:7]:
            poll.votes.create_vote(poll, voter, {option_b.id: 1, option_a.id: 2})
        for voter in users[7:9]:
            poll.votes.create_vote(poll, voter, {option_c.id: 1, option_b.id: 2})

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.winner_option_id == option_b.id
        assert len(rcv_result.rounds) == EXPECTED_MULTI_ROUND_COUNT
        round1 = rcv_result.rounds[0]
        final_round = rcv_result.rounds[-1]
        assert round1.vote_counts[option_b.id] == EXPECTED_CENTER_SQUEEZE_ROUND1_B_VOTES
        assert final_round.vote_counts[option_b.id] == EXPECTED_CENTER_SQUEEZE_FINAL_B_VOTES
        # Round 1 and the final round must actually disagree, or this test proves nothing.
        assert round1.vote_counts[option_b.id] != final_round.vote_counts[option_b.id]

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        option_stats = response.context["option_stats"]
        stats_by_id = {s["option"].id: s for s in option_stats}
        assert stats_by_id[option_b.id]["final_votes"] == EXPECTED_CENTER_SQUEEZE_FINAL_B_VOTES

    def test_final_percentage_denominator_excludes_exhausted_ballots(
        self, client, user, other_user, book_club, poll_with_three_options, other_membership
    ):
        """final_percentage must divide by the final round's active votes, not total votes cast.

        2 of the 9 ballots in this scenario only rank the option eliminated in round 1
        and have no next choice, so they're exhausted by the final round:
        final_round_total_active_votes (7) differs from total_votes (9). Dividing by
        total_votes instead would silently produce a different, wrong percentage.
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_three_options
        option_a, option_b, option_c = list(poll.options.order_by("option_index"))
        _cast_three_round_exhaustion_votes(poll, option_a, option_b, option_c, user, other_user)

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.total_ballots == EXPECTED_THREE_ROUND_TOTAL_BALLOTS
        assert rcv_result.exhausted_ballots == EXPECTED_THREE_ROUND_EXHAUSTED_BALLOTS
        final_round = rcv_result.rounds[-1]
        assert final_round.total_active_votes == EXPECTED_THREE_ROUND_FINAL_VOTES
        # Confirm the two possible denominators actually differ, or this test proves nothing.
        assert final_round.total_active_votes != rcv_result.total_ballots

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        option_stats = response.context["option_stats"]
        stats_by_id = {s["option"].id: s for s in option_stats}
        winner_stats = stats_by_id[option_a.id]
        assert winner_stats["final_votes"] == EXPECTED_THREE_ROUND_FINAL_VOTES
        assert winner_stats["final_percentage"] == EXPECTED_THREE_ROUND_FINAL_PERCENTAGE

    def test_eliminated_rcv_option_has_none_not_zero_final_stats(
        self, client, user, other_user, book_club, poll_with_three_options, other_membership
    ):
        """An option eliminated before the final round gets None, not 0, for final stats.

        None renders as an em-dash in the template; 0 is a legitimate (falsy) vote count
        for an option that IS in the final round. Asserting `is None` here (rather than a
        falsy check) is what catches a mutation that defaults these fields to 0 instead of
        None - 0 would pass a falsy assertion just as well as None does.
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_three_options
        option_a, option_b, option_c = list(poll.options.order_by("option_index"))
        _cast_three_round_exhaustion_votes(poll, option_a, option_b, option_c, user, other_user)

        _close_poll(poll)

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        option_stats = response.context["option_stats"]
        stats_by_id = {s["option"].id: s for s in option_stats}
        # option_b (eliminated round 2) and option_c (eliminated round 1) never appear in
        # the final round's vote_counts, so both must be None, not 0.
        assert stats_by_id[option_b.id]["final_votes"] is None
        assert stats_by_id[option_b.id]["final_percentage"] is None
        assert stats_by_id[option_c.id]["final_votes"] is None
        assert stats_by_id[option_c.id]["final_percentage"] is None


@pytest.mark.django_db
class TestWinnerRationale:
    """Tests for the winner_rationale context built for the poll detail winner card."""

    def test_outright_first_round_win_has_no_rationale(
        self, client, user, other_user, book_club, poll_with_four_options, other_membership
    ):
        """A plain 1-round majority win needs no explanation, so rationale is omitted."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))
        third_user = _create_test_user("third", poll, user)

        # user and other_user vote for option 1 (majority), third_user votes elsewhere.
        poll.votes.create_vote(poll, user, {options[0].id: 1, options[1].id: 2})
        poll.votes.create_vote(poll, other_user, {options[0].id: 1, options[2].id: 2})
        poll.votes.create_vote(poll, third_user, {options[1].id: 1, options[0].id: 2})

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert len(rcv_result.rounds) == 1
        assert rcv_result.rounds[0].is_tie_break is False

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context["winner_rationale"] is None

    def test_multi_round_win_names_the_deciding_round(
        self, client, user, other_user, book_club, poll_with_three_options, other_membership
    ):
        """A win that takes multiple rounds should say which round decided it.

        Center-squeeze scenario: option A leads on first choices but never gets a
        majority; C is eliminated and its votes transfer to B, who then wins the
        majority in round 2 - a genuine comeback the round-1 leader "lost".
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_three_options
        option_a, option_b, option_c = list(poll.options.order_by("option_index"))

        users = [user, other_user, *_create_additional_users(poll, user, 7)]

        # option_a: 4 first-choice votes, 2nd choice -> option_c
        for voter in users[0:4]:
            poll.votes.create_vote(poll, voter, {option_a.id: 1, option_c.id: 2})
        # option_b: 3 first-choice votes, 2nd choice -> option_a
        for voter in users[4:7]:
            poll.votes.create_vote(poll, voter, {option_b.id: 1, option_a.id: 2})
        # option_c: 2 first-choice votes, 2nd choice -> option_b
        for voter in users[7:9]:
            poll.votes.create_vote(poll, voter, {option_c.id: 1, option_b.id: 2})

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.winner_option_id == option_b.id
        assert len(rcv_result.rounds) == EXPECTED_MULTI_ROUND_COUNT
        assert rcv_result.rounds[-1].is_tie_break is False

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        rationale = response.context["winner_rationale"]
        assert rationale is not None
        assert rationale["round_number"] == EXPECTED_MULTI_ROUND_COUNT
        assert rationale["total_rounds"] == EXPECTED_MULTI_ROUND_COUNT
        assert rationale["is_tie_break"] is False

    def test_tie_broken_win_includes_tie_break_context(
        self, client, user, other_user, book_club, poll_with_two_options, other_membership
    ):
        """A win decided by tie-break must surface the existing tie_break_context sentence."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_two_options
        option_a, option_b = list(poll.options.order_by("option_index"))

        third_user = _create_test_user("third", poll, user)
        fourth_user = _create_test_user("fourth", poll, user)

        poll.votes.create_vote(poll, user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, other_user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, third_user, {option_b.id: 1, option_a.id: 2})
        poll.votes.create_vote(poll, fourth_user, {option_b.id: 1})

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.winner_option_id == option_b.id
        assert len(rcv_result.rounds) == 1
        assert rcv_result.rounds[0].is_tie_break is True

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        rationale = response.context["winner_rationale"]
        assert rationale is not None
        assert rationale["round_number"] == 1
        assert rationale["total_rounds"] == 1
        assert rationale["is_tie_break"] is True
        assert rationale["tie_break_context"]


@pytest.mark.django_db
class TestOptionStatsStandardPoll:
    """Tests that single-choice (standard) polls are unaffected by the RCV table changes."""

    def test_standard_poll_option_stats_unaffected(self, client, user, other_user, book_club):
        """Standard polls keep their existing sort order and get no RCV-only fields.

        The higher-vote option here (option_y, 2 votes) deliberately has the HIGHER
        option_index. If vote-count order and option_index order instead coincided (as
        they used to, with the leader at the lower index), a mutation that collapses the
        sort to plain option_index order would produce an identical-looking result and
        this test wouldn't catch it. With them disagreeing, a broken sort puts option_x
        (1 vote, lower index) first instead of option_y.
        """
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Standard Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save()
        book_x = Book.objects.create(title="Book X", author="Author X")
        book_y = Book.objects.create(title="Book Y", author="Author Y")
        option_x = BookClubPollOption.objects.create(poll=poll, book=book_x, option_index=1, added_by_user=user)
        option_y = BookClubPollOption.objects.create(poll=poll, book=book_y, option_index=2, added_by_user=user)

        third_user = _create_test_user("third", poll, user)

        poll.votes.create_vote(poll, user, {option_y.id: 1})
        poll.votes.create_vote(poll, other_user, {option_y.id: 1})
        poll.votes.create_vote(poll, third_user, {option_x.id: 1})

        _close_poll(poll)

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context.get("rcv_rounds_data") is None
        assert response.context.get("winner_rationale") is None

        option_stats = response.context["option_stats"]
        assert option_stats[0]["option"].id == option_y.id
        assert option_stats[0]["first_choice_votes"] == EXPECTED_STANDARD_LEADER_VOTES
        assert option_stats[0]["final_votes"] is None
        assert option_stats[0]["final_percentage"] is None
        assert option_stats[1]["option"].id == option_x.id

        content = response.content.decode()
        assert "Round 1" not in content
        assert ">Final<" not in content


@pytest.mark.django_db
class TestCalculateWinnerAgreesWithRounds:
    """`calculate_winner()` must agree with `calculate_ranked_choice_rounds()`.

    They used to be two independent instant-runoff implementations with different
    tie-break rules: `calculate_winner()` broke ties by earliest-added option, while
    `calculate_ranked_choice_rounds()` (what the poll detail page actually shows) breaks
    them with Borda points. That let `set_winner_as_current_book()` set a different book
    as the club's current book than the poll detail page had just declared the winner
    with a trophy. `calculate_winner()` now delegates to the rounds algorithm, so they
    can no longer disagree.
    """

    def test_winner_matches_rounds_result_on_tied_first_choice_votes(
        self, user, other_user, poll_with_two_options, other_membership
    ):
        """Ballots tied 2-2 on first choice, where Borda points pick the higher-index book.

        Same ballot construction as
        TestOptionStatsRCVOrdering.test_winner_is_first_despite_tied_first_choice_votes:
        the old earliest-added tie-break would have picked option_a here, but Borda
        points (and the poll detail page) pick option_b.
        """
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_two_options
        option_a, option_b = list(poll.options.order_by("option_index"))

        third_user = _create_test_user("third", poll, user)
        fourth_user = _create_test_user("fourth", poll, user)

        poll.votes.create_vote(poll, user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, other_user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, third_user, {option_b.id: 1, option_a.id: 2})
        poll.votes.create_vote(poll, fourth_user, {option_b.id: 1})

        _close_poll(poll)

        rcv_result = poll.calculate_ranked_choice_rounds()
        assert rcv_result is not None
        assert rcv_result.winner_option_id == option_b.id

        winner = poll.calculate_winner()
        assert winner is not None
        assert winner.id == rcv_result.winner_option_id

    def test_set_winner_as_current_book_matches_poll_detail_winner(
        self, client, user, other_user, book_club, poll_with_two_options, other_membership
    ):
        """The book set as current must be the same one the poll detail page shows as winner."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_two_options
        option_a, option_b = list(poll.options.order_by("option_index"))

        third_user = _create_test_user("third", poll, user)
        fourth_user = _create_test_user("fourth", poll, user)

        poll.votes.create_vote(poll, user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, other_user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, third_user, {option_b.id: 1, option_a.id: 2})
        poll.votes.create_vote(poll, fourth_user, {option_b.id: 1})

        _close_poll(poll)

        # `user` is the book club admin (see the `book_club` fixture).
        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK
        displayed_winner = response.context["winner"]
        assert displayed_winner.id == option_b.id

        winner_option, was_set = poll.set_winner_as_current_book(set_by_user=user)
        assert was_set is True
        assert winner_option.id == displayed_winner.id

        book_club.refresh_from_db()
        assert book_club.current_book_id == displayed_winner.book_id


def _closed_results_html(client, user, book_club, poll) -> str:
    """Load the closed poll page as ``user`` and return its HTML."""
    client.force_login(user)
    url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
    response = client.get(url)
    assert response.status_code == HTTPStatus.OK
    return response.content.decode()


@pytest.mark.django_db
class TestClosedResultsSayWinnerOnce:
    """Closed results lead with the winner once, with the extras kept out of the way."""

    def test_single_round_win_is_said_once(
        self, client, user, other_user, book_club, poll_with_four_options, other_membership
    ):
        """A 1-round win shows the hero only: no trophy row, no step-through, explainer behind a tap."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))
        third_user = _create_test_user("third", poll, user)
        poll.votes.create_vote(poll, user, {options[0].id: 1})
        poll.votes.create_vote(poll, other_user, {options[0].id: 1})
        poll.votes.create_vote(poll, third_user, {options[1].id: 1})
        _close_poll(poll)

        html = _closed_results_html(client, user, book_club, poll)

        assert html.count("fa-trophy") == 1  # the winner card's, nowhere else
        assert "bg-success/10" not in html
        assert "Step Through the Voting Process" not in html
        assert "wins with majority" not in html
        assert "1 rounds" not in html
        assert '<details id="ranked-choice-explainer"' in html
        assert "How was this decided?" in html
        assert "About Ranked-Choice Voting" not in html
        assert "3 votes" in html
        assert "&middot; ranked choice" in html
        assert ">Closed</span>" not in html
        assert ">Ranked Choice</span>" not in html

    def test_multi_round_win_keeps_step_through(
        self, client, user, other_user, book_club, poll_with_three_options, other_membership
    ):
        """With more than one round there is something to step through, so the panel stays."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_three_options
        option_a, option_b, option_c = list(poll.options.order_by("option_index"))
        _cast_three_round_exhaustion_votes(poll, option_a, option_b, option_c, user, other_user)
        _close_poll(poll)

        html = _closed_results_html(client, user, book_club, poll)

        assert "Step Through the Voting Process" in html
        assert f"{EXPECTED_THREE_ROUND_COUNT} rounds</span>" in html

    def test_single_round_tie_break_keeps_step_through(
        self, client, user, other_user, book_club, poll_with_two_options, other_membership
    ):
        """A 1-round win settled by tie-break keeps the panel for its points, with the singular label."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_two_options
        option_a, option_b = list(poll.options.order_by("option_index"))
        third_user = _create_test_user("third", poll, user)
        fourth_user = _create_test_user("fourth", poll, user)
        poll.votes.create_vote(poll, user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, other_user, {option_a.id: 1, option_b.id: 2})
        poll.votes.create_vote(poll, third_user, {option_b.id: 1, option_a.id: 2})
        poll.votes.create_vote(poll, fourth_user, {option_b.id: 1})
        _close_poll(poll)

        html = _closed_results_html(client, user, book_club, poll)

        assert "Step Through the Voting Process" in html
        assert "1 round</span>" in html

    def test_standard_poll_meta_line_has_no_voting_type(self, client, user, book_club):
        """A standard poll's results say only how many votes there were."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(days=2),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Standard Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save()
        book = Book.objects.create(title="Test Book", author="Test Author")
        option = BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)
        poll.votes.create_vote(poll, user, {option.id: 1})
        _close_poll(poll)

        html = _closed_results_html(client, user, book_club, poll)

        meta = html.split("All Results")[1].split("</p>")[0]
        assert " ".join(meta.split()).endswith("1 vote")
        assert "ranked choice" not in html.lower().split("all results")[1]
        assert ">Standard</span>" not in html
        assert "How was this decided?" not in html
