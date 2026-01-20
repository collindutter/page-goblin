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
        password="pass",  # noqa: S106
    )
    poll.book_club.add_member(new_user, is_admin=False, added_by_user=admin_user)
    return new_user


def _create_additional_users(poll: BookClubPoll, admin_user: User, count: int) -> list[User]:
    """Create multiple test users and add them to the poll's book club."""
    return [_create_test_user(f"user{i}", poll, admin_user) for i in range(3, 3 + count)]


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

    def test_tie_break_prefers_more_mentions(self, poll_with_four_options, user, other_user, other_membership):
        """Test that tie-breaker prefers options with more total mentions across all ballots."""
        _ = other_membership  # Required fixture for permissions
        poll = poll_with_four_options
        options = list(poll.options.order_by("option_index"))

        # Create additional users
        users = [user, other_user, *_create_additional_users(poll, user, 2)]

        # Set up votes where all 4 options have 1 first-choice vote each,
        # but options[1] appears as a ranking on more ballots (higher total mentions)
        # - options[0]: 1 first-choice, appears on 1 ballot (1 mention)
        # - options[1]: 1 first-choice, appears on 3 ballots (3 mentions) <- should win tie
        # - options[2]: 1 first-choice, appears on 2 ballots (2 mentions)
        # - options[3]: 1 first-choice, appears on 2 ballots (2 mentions)
        poll.votes.create_vote(poll, users[0], {options[0].id: 1})  # Only ranks option 0
        poll.votes.create_vote(poll, users[1], {options[1].id: 1, options[2].id: 2})  # Ranks 1, 2
        poll.votes.create_vote(poll, users[2], {options[2].id: 1, options[1].id: 2, options[3].id: 3})  # Ranks 2, 1, 3
        poll.votes.create_vote(poll, users[3], {options[3].id: 1, options[1].id: 2})  # Ranks 3, 1

        _close_poll(poll)
        result = poll.calculate_ranked_choice_rounds()

        assert result is not None
        # options[1] has the most total mentions (3), so should win the tie-break
        assert result.winner_option_id == options[1].id
        # Should be marked as a tie-break since all started with 1 vote
        final_round = result.rounds[-1]
        assert final_round.is_tie_break is True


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
        """Test that active polls don't get rcv_rounds_data."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Active RCV Poll",
        )
        book = Book.objects.create(title="Test Book", author="Test Author")
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert response.context.get("rcv_rounds_data") is None
