"""Tests for the Wrapped "kingmaker" slide: whose first choice won the most of the year's polls."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import (
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
    BookClubPollVoteOption,
)
from core.services.wrapped_kingmaker import (
    MAX_STRIP_POLLS,
    WrappedKingmaker,
    build_kingmaker,
    kingmaker_for,
)
from core.tests.test_wrapped import YEAR, _at, _book, _finish, _rate

User = get_user_model()
STANDARD = BookClubPoll.VotingType.STANDARD
RANKED = BookClubPoll.VotingType.RANKED_CHOICE


@pytest.fixture(autouse=True)
def _wrapped_on(settings) -> None:
    """These tests cover the launched feature."""
    settings.WRAPPED_ENABLED = True


@pytest.fixture
def club(book_club, user, other_user, other_membership, book_club_config):
    """Four members (Test, Other, Third and Chelsea) in a 5-star club, with one finished book."""
    third = User.objects.create_user(username="thirduser", email="third@example.com", first_name="Third")
    chelsea = User.objects.create_user(username="chelsea", email="chelsea@example.com", first_name="Chelsea")
    for member in (third, chelsea):
        book_club.add_member(user=member, added_by_user=user)
    book = _book("Already read")
    _finish(book_club, book, user, finished=_at(12, 1))
    _rate(book_club, book, user, 4.0)
    return user, other_user, third, chelsea


_poll_count = iter(range(10_000))


def _poll(
    book_club,
    owner,
    ballots: dict,
    *,
    winner: int | None = 0,
    voting_type=STANDARD,
    status=BookClubPoll.Status.CLOSED,
    closes=None,
    finalize: bool = True,
    options: int = 3,
) -> BookClubPoll:
    """Make a poll with ``options`` books; ``ballots`` maps a member to their first choice's index.

    Ranked ballots rank the rest after the first choice. With ``finalize`` the club sets
    option ``winner`` as its book, the way finishing a poll does.
    """
    n = next(_poll_count)
    closes = closes or _at(6)
    poll = BookClubPoll.objects.create(
        book_club=book_club,
        owned_by_user=owner,
        voting_type=voting_type,
        status=status,
        poll_opens_at=closes - timedelta(days=7),
        poll_closes_at=closes,
    )
    opts = [
        BookClubPollOption.objects.create(poll=poll, book=_book(f"Poll {n} book {i}"), option_index=i)
        for i in range(options)
    ]
    for member, first in ballots.items():
        vote = BookClubPollVote.objects.create(poll=poll, user=member)
        order = [first] + [i for i in range(options) if i != first]
        if voting_type == STANDARD:
            order = order[:1]
        for rank, index in enumerate(order, 1):
            BookClubPollVoteOption.objects.create(vote=vote, option=opts[index], rank=rank)
    if finalize and winner is not None:
        _finish(book_club, opts[winner].book, owner, poll=poll, finished=closes + timedelta(days=20))
    return poll


def _king(book_club, viewer) -> WrappedKingmaker | None:
    return build_kingmaker(book_club.get_wrapped(YEAR, viewer))


class TestCounting:
    """Who gets crowned, per poll type."""

    def test_standard_polls_count_the_single_choice(self, book_club, club):
        """In standard polls the one choice on a ballot is the first choice."""
        user, other, third, chelsea = club
        for _ in range(3):
            _poll(book_club, user, {chelsea: 0, user: 1, other: 1, third: 2})

        king = _king(book_club, user)

        assert king is not None
        assert king.leaders == [chelsea]
        assert (king.wins, king.polls, king.ballots) == (3, 3, 12)
        assert king.names == "Chelsea"

    def test_ranked_polls_count_rank_one_only(self, book_club, club):
        """A second choice that wins doesn't count: only rank 1 does."""
        user, other, third, chelsea = club
        for _ in range(3):
            # Option 1 is everyone else's second choice, and the club set it as the book.
            _poll(book_club, user, {chelsea: 0, user: 1, other: 2, third: 1}, winner=1, voting_type=RANKED)

        king = _king(book_club, chelsea)

        assert king is not None
        assert {u.pk for u in king.leaders} == {user.pk, third.pk}
        assert king.wins == 3
        assert king.viewer_wins == 0

    def test_mixed_poll_types_add_up(self, book_club, club):
        """Standard and ranked polls both count toward the same total."""
        user, other, _, chelsea = club
        _poll(book_club, user, {chelsea: 0, other: 1})
        _poll(book_club, user, {chelsea: 2, other: 1}, winner=2, voting_type=RANKED)
        _poll(book_club, user, {chelsea: 1, other: 0}, winner=0, voting_type=RANKED)

        king = _king(book_club, user)

        assert king is not None
        assert king.leaders == [chelsea]
        assert (king.wins, king.polls) == (2, 3)

    def test_winner_is_the_book_the_poll_produced(self, book_club, club):
        """The book the club set from the poll is the winner, even when it isn't the top vote-getter."""
        user, other, third, chelsea = club
        for _ in range(3):
            # Most ballots back option 0, but the club set option 2 from this poll.
            _poll(book_club, user, {user: 0, other: 0, third: 0, chelsea: 2}, winner=2)

        king = _king(book_club, user)

        assert king is not None
        assert king.leaders == [chelsea]

    def test_unfinalized_poll_uses_its_own_result(self, book_club, club):
        """A closed poll nobody set a book from still has a winner: the one its page shows."""
        user, other, third, chelsea = club
        for _ in range(3):
            _poll(book_club, user, {user: 1, other: 1, third: 0, chelsea: 1}, winner=None)

        king = _king(book_club, chelsea)

        assert king is not None
        assert king.wins == 3
        assert king.viewer_is_leader
        assert king.names == "You, Other and Test"

    def test_only_polls_closed_in_the_year_count(self, book_club, club):
        """Polls closing last year or next year belong to those years' recaps."""
        user, other, _, chelsea = club
        _poll(book_club, user, {chelsea: 0, other: 1}, closes=_at(12, 20, year=YEAR - 1))
        _poll(book_club, user, {chelsea: 0, other: 1}, closes=_at(1, 20, year=YEAR + 1))
        _poll(book_club, user, {chelsea: 0, other: 1})
        _poll(book_club, user, {chelsea: 0, other: 1})

        assert _king(book_club, user) is None  # two polls in the year

        _poll(book_club, user, {chelsea: 0, other: 1})
        king = _king(book_club, user)
        assert king is not None
        assert (king.wins, king.polls) == (3, 3)


class TestThresholds:
    """When the slide shows at all."""

    def test_too_few_polls_is_none(self, book_club, club):
        """Two polls aren't enough to crown anyone."""
        user, _, _, chelsea = club
        _poll(book_club, user, {chelsea: 0})
        _poll(book_club, user, {chelsea: 0})

        assert _king(book_club, user) is None

    def test_polls_without_ballots_dont_count(self, book_club, club):
        """A closed poll nobody voted in isn't one of the year's polls."""
        user, _, _, chelsea = club
        _poll(book_club, user, {chelsea: 0})
        _poll(book_club, user, {chelsea: 0})
        _poll(book_club, user, {})

        assert _king(book_club, user) is None

    def test_one_win_is_not_enough(self, book_club, club):
        """The kingmaker's first choice has to win at least twice."""
        user, other, third, _ = club
        _poll(book_club, user, {user: 0, other: 1, third: 2}, winner=0)
        _poll(book_club, user, {user: 0, other: 1, third: 2}, winner=1)
        _poll(book_club, user, {user: 0, other: 1, third: 2}, winner=2)

        assert _king(book_club, user) is None

    def test_needs_a_third_of_the_polls(self, book_club, club):
        """Two wins of seven polls isn't enough; two of six is (a third)."""
        user, other, third, _ = club
        for winner in (0, 0, 3, 3, 3, 3):
            _poll(book_club, user, {user: 0, other: 1, third: 2}, winner=winner, options=4)

        king = _king(book_club, user)
        assert king is not None
        assert king.wins == 2

        _poll(book_club, user, {user: 0, other: 1, third: 2}, winner=3, options=4)

        assert _king(book_club, user) is None

    def test_club_without_polls_hides_the_slide(self, book_club, club):
        """Clubs where admins pick the books never see it."""
        wrapped = book_club.get_wrapped(YEAR, club[0])

        assert wrapped.kingmaker is None
        assert "kingmaker" not in wrapped.slides

    def test_slide_sits_after_best_taste(self, book_club, club):
        """The slide follows the best-taste slide."""
        user, other, _, chelsea = club
        for _ in range(3):
            _poll(book_club, user, {chelsea: 0, other: 1})
        book = _book("Suggested")
        _finish(book_club, book, user, suggested_by=other, finished=_at(11))
        _rate(book_club, book, user, 4.0)

        slides = book_club.get_wrapped(YEAR, user).slides

        assert slides.index("kingmaker") == slides.index("suggesters") + 1


class TestTiesAndLeavers:
    """Ties are named together; members who left are never named."""

    def test_tie_names_everyone_viewer_first(self, book_club, club):
        """Two members with the same wins share the crown."""
        user, other, _, chelsea = club
        _poll(book_club, user, {chelsea: 0, user: 0, other: 1})
        _poll(book_club, user, {chelsea: 0, user: 1, other: 1}, winner=0)
        _poll(book_club, user, {chelsea: 2, user: 1, other: 0}, winner=1)

        king = _king(book_club, user)

        assert king is not None
        assert king.leaders == [user, chelsea]
        assert king.names == "You and Chelsea"
        assert king.is_tie
        assert king.speaks_to_you
        assert king.strip == []

    def test_big_tie_gives_a_count(self, book_club, club):
        """Four members tied read as "4 of you"."""
        user, other, third, chelsea = club
        everyone = {user: 0, other: 0, third: 0, chelsea: 0}
        for _ in range(3):
            _poll(book_club, user, everyone)

        king = _king(book_club, user)

        assert king is not None
        assert king.names == "4 of you"
        assert king.speaks_to_you

    def test_member_who_left_is_never_named(self, book_club, club):
        """The best current member is crowned when someone who left won more."""
        user, other, third, chelsea = club
        _poll(book_club, user, {chelsea: 0, other: 0, third: 1})
        _poll(book_club, user, {chelsea: 0, other: 0, third: 0})
        _poll(book_club, user, {chelsea: 0, other: 1, third: 0})
        _poll(book_club, user, {chelsea: 1, other: 1, third: 0}, winner=1)
        BookClubMembership.objects.filter(book_club=book_club, user=chelsea).delete()

        king = _king(book_club, user)

        assert king is not None
        assert chelsea not in king.leaders
        assert king.leaders == [other]
        assert king.wins == 3
        # Their ballots still count as the club's ballots.
        assert king.ballots == 12

    def test_only_leavers_qualify_is_none(self, book_club, club):
        """When nobody still in the club won twice, the slide hides."""
        user, other, _, chelsea = club
        for _ in range(3):
            _poll(book_club, user, {chelsea: 0, other: 1})
        BookClubMembership.objects.filter(book_club=book_club, user=chelsea).delete()

        assert _king(book_club, user) is None


class TestPrivacy:
    """Only ballots the club can already see count: closed polls (View Voters)."""

    @pytest.mark.parametrize(
        "status", [BookClubPoll.Status.ACTIVE, BookClubPoll.Status.CANCELLED, BookClubPoll.Status.DRAFT]
    )
    def test_only_closed_polls_count(self, book_club, club, status):
        """Open, draft and canceled polls show no ballots, so they're left out."""
        user, other, _, chelsea = club
        _poll(book_club, user, {chelsea: 0, other: 1})
        _poll(book_club, user, {chelsea: 0, other: 1})
        _poll(book_club, user, {chelsea: 0, other: 1}, status=status)

        assert _king(book_club, user) is None

    def test_closed_polls_show_every_ballot_to_members(self, client, book_club, club):
        """The premise: a member sees who chose what on a closed poll's page."""
        user, other, _, chelsea = club
        poll = _poll(book_club, user, {chelsea: 0, other: 1}, voting_type=RANKED)
        client.force_login(other)

        response = client.get(reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id}))

        content = response.content.decode()
        assert "View Voters" in content
        assert "1st Choice" in content
        assert "chelsea" in content


class TestViewer:
    """The reader's own line."""

    def test_viewer_line(self, book_club, club):
        """A member who isn't crowned sees how their own first choices did."""
        user, other, _, chelsea = club
        _poll(book_club, user, {chelsea: 0, user: 0})
        _poll(book_club, user, {chelsea: 0, user: 1})
        _poll(book_club, user, {chelsea: 0, user: 1})

        king = _king(book_club, user)

        assert king is not None
        assert king.show_viewer_line
        assert (king.viewer_wins, king.viewer_voted) == (1, 3)
        never_voted = _king(book_club, other)
        assert never_voted is not None
        assert not never_voted.show_viewer_line

    def test_strip_marks_the_kingmakers_wins_in_order(self, book_club, club):
        """One square per poll, oldest first, crowned where the kingmaker won."""
        user, _, _, chelsea = club
        _poll(book_club, user, {chelsea: 0}, closes=_at(3))
        _poll(book_club, user, {chelsea: 1, user: 0}, winner=0, closes=_at(5))
        _poll(book_club, user, {chelsea: 0}, closes=_at(9))

        king = _king(book_club, user)

        assert king is not None
        assert king.strip == [True, False, True]

    def test_strip_left_out_for_very_many_polls(self, book_club, club):
        """Past the limit there's no row of squares."""
        user, _, _, chelsea = club
        for i in range(MAX_STRIP_POLLS + 1):
            _poll(book_club, user, {chelsea: 0}, closes=_at(6) + timedelta(hours=i))

        king = _king(book_club, user)

        assert king is not None
        assert king.strip == []
        assert king.polls == MAX_STRIP_POLLS + 1

    def test_computed_once_per_recap(self, book_club, club, django_assert_num_queries):
        """The slide list and the template share one calculation."""
        user, _, _, chelsea = club
        for _ in range(3):
            _poll(book_club, user, {chelsea: 0})
        wrapped = book_club.get_wrapped(YEAR, user)
        first = kingmaker_for(wrapped)

        with django_assert_num_queries(0):
            assert wrapped.kingmaker is first


class TestSlide:
    """The rendered slide."""

    def _content(self, client, book_club, viewer) -> str:
        client.force_login(viewer)
        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))
        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        start = content.index(">Kingmaker<")
        return content[start : content.index("</section>", start)]

    def test_someone_else_crowned(self, client, book_club, club):
        """Other members see the kingmaker's name and their own line."""
        user, _, _, chelsea = club
        _poll(book_club, user, {chelsea: 0, user: 0})
        _poll(book_club, user, {chelsea: 0, user: 1})
        _poll(book_club, user, {chelsea: 0, user: 1})

        slide = self._content(client, book_club, user)

        assert ">Chelsea</h2>" in slide
        assert "Their first choice won <strong>3 of 3</strong> polls" in slide
        assert "The club reads what Chelsea wants." in slide
        assert "Your first choice won <strong>1 of 3</strong>." in slide
        assert "3 polls, 6 ballots cast" in slide
        assert slide.count("pg-wr-king-poll is-won") == 3

    def test_viewer_crowned(self, client, book_club, club):
        """The kingmaker reads about themselves, with confetti."""
        user, _, _, chelsea = club
        for _ in range(3):
            _poll(book_club, user, {chelsea: 0, user: 1})

        client.force_login(chelsea)
        content = client.get(
            reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})
        ).content.decode()
        slide = self._content(client, book_club, chelsea)

        assert ">You</h2>" in slide
        assert "Your first choice won <strong>3 of 3</strong> polls. The club reads what you want." in slide
        assert "Crowns are your wins." in slide
        assert "Your first choice won <strong>" in slide
        section = content[content.rindex("<section", 0, content.index(">Kingmaker<")) : content.index(">Kingmaker<")]
        assert "pg-wr-confetti" in section

    def test_tie_wording(self, client, book_club, club):
        """A tie names both and says "each"."""
        user, other, _, chelsea = club
        _poll(book_club, user, {chelsea: 0, other: 0, user: 1})
        _poll(book_club, user, {chelsea: 0, other: 0, user: 1})
        _poll(book_club, user, {chelsea: 2, other: 0, user: 1}, winner=1)

        slide = self._content(client, book_club, user)

        assert ">Chelsea and Other</h2>" in slide
        assert "Their first choices each won <strong>2 of 3</strong> polls. A shared crown." in slide
        assert "Your first choice won <strong>1 of 3</strong>." in slide
        assert "pg-wr-king-strip" not in slide

    def test_long_name_with_emoji_and_ten_point_club(self, client, book_club, club, book_club_config):
        """Long names and emoji go through untouched; the rating scale doesn't matter here."""
        user, _, _, chelsea = club
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        chelsea.first_name = "Maximiliana-Bartholomea 📚✨"
        chelsea.save()
        for _ in range(3):
            _poll(book_club, user, {chelsea: 0, user: 0})

        slide = self._content(client, book_club, user)

        assert ">You and Maximiliana-Bartholomea 📚✨</h2>" in slide

    def test_two_member_club(self, client, book_club, user, other_user, other_membership, book_club_config):
        """A two-person club can have a kingmaker too."""
        book = _book("Read")
        _finish(book_club, book, user, finished=_at(12, 1))
        _rate(book_club, book, user, 4.0)
        for _ in range(3):
            _poll(book_club, user, {other_user: 0, user: 1})

        slide = self._content(client, book_club, user)

        assert ">Other</h2>" in slide
        assert "Your first choice won <strong>0 of 3</strong>. Next year's ballot is waiting." in slide

    def test_viewer_who_rated_nothing_still_sees_it(self, client, book_club, club):
        """Reading and voting are separate: a member with no ratings still gets the slide."""
        user, other, _, chelsea = club
        for _ in range(3):
            _poll(book_club, user, {chelsea: 0, other: 1})

        slide = self._content(client, book_club, other)

        assert ">Chelsea</h2>" in slide
        assert "Your first choice won <strong>0 of 3</strong>." in slide

    def test_big_club(self, client, book_club, user, book_club_config):
        """Twelve-plus members: the strip and counts still add up."""
        members = [
            User.objects.create_user(username=f"m{i}", email=f"m{i}@example.com", first_name=f"Member{i}")
            for i in range(13)
        ]
        for member in members:
            book_club.add_member(user=member, added_by_user=user)
        book = _book("Read")
        _finish(book_club, book, user, finished=_at(12, 1))
        _rate(book_club, book, user, 4.0)
        for k in range(4):
            _poll(book_club, user, {m: (0 if m == members[0] else (i + k) % 3) for i, m in enumerate(members)})

        slide = self._content(client, book_club, user)

        assert ">Member0</h2>" in slide
        assert "4 polls, 52 ballots cast" in slide
