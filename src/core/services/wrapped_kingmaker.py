"""The Wrapped "kingmaker" slide: whose first choice won the most of the year's book polls.

Privacy: members already see every ballot of a closed poll. Its results table lists, for each
book, who ranked it 1st, 2nd and so on (ranked choice) or who voted for it (standard), under
"View Voters", and no club or poll setting hides that. Active, draft and canceled polls show
no ballots, so only closed polls count here, and the slide never says more than that table.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from core.services.wrapped import MAX_TIED_NAMES, year_window

if TYPE_CHECKING:
    from core.models import BookClubPoll, User
    from core.services.wrapped import ClubWrapped

# The club needs this many closed polls with ballots in the year before anyone is crowned.
MIN_KINGMAKER_POLLS = 3
# And the kingmaker's first choice has to have won at least this many of them...
MIN_KINGMAKER_WINS = 2
# ...and at least this share of them, so "2 of 20" doesn't crown anyone.
MIN_KINGMAKER_WIN_SHARE = 1 / 3
# The row of one square per poll shows up to this many polls; past that it's left out.
MAX_STRIP_POLLS = 24

# Where the computed slide is kept on the ClubWrapped, so the slide list and the template
# share one calculation.
_CACHE_KEY = "_kingmaker_cache"


@dataclass(frozen=True)
class WrappedKingmaker:
    """Whose first choice won the most of the year's polls.

    ``leaders`` are the current members tied for the most wins, the viewer first. Members who
    left still count as voters (their ballots helped pick the winners) but are never named.
    """

    leaders: list[User]
    names: str
    wins: int
    polls: int
    ballots: int
    viewer_is_leader: bool
    viewer_voted: int
    viewer_wins: int
    # One entry per poll, oldest first: True where the kingmaker's first choice won. Only
    # for a single kingmaker, and only up to MAX_STRIP_POLLS polls.
    strip: list[bool] = field(default_factory=list)

    @property
    def is_tie(self) -> bool:
        """True when more than one member shares the crown."""
        return len(self.leaders) > 1

    @property
    def speaks_to_you(self) -> bool:
        """True when the slide's line talks to the reader: they're crowned, or it says "4 of you"."""
        return self.viewer_is_leader or len(self.leaders) > MAX_TIED_NAMES

    @property
    def show_viewer_line(self) -> bool:
        """True when the viewer voted this year and isn't already the one being crowned."""
        return bool(self.viewer_voted) and not self.viewer_is_leader


def kingmaker_for(wrapped: ClubWrapped) -> WrappedKingmaker | None:
    """Return the kingmaker slide for ``wrapped``, computed once per recap."""
    cache = wrapped.__dict__
    if _CACHE_KEY not in cache:
        cache[_CACHE_KEY] = build_kingmaker(wrapped)
    return cache[_CACHE_KEY]


def _poll_winners(book_club_id: object, polls: list[BookClubPoll]) -> dict:
    """Map each poll's id to the book it produced.

    That's the book the club set from the poll when there is one, else the poll's own result
    (the same winner its page shows).
    """
    from core.models import BookClubCurrentBookHistory  # noqa: PLC0415

    winners: dict = {}
    produced = (
        BookClubCurrentBookHistory.objects.filter(book_club_id=book_club_id, set_from_poll__in=polls)
        .order_by("set_at")
        .values_list("set_from_poll_id", "book_id")
    )
    for poll_id, book_id in produced:
        winners.setdefault(poll_id, book_id)
    for poll in polls:
        if poll.pk not in winners:
            option = poll.calculate_winner()
            if option is not None:
                winners[poll.pk] = option.book_id
    return winners


def build_kingmaker(wrapped: ClubWrapped) -> WrappedKingmaker | None:
    """Work out whose first choice won the most closed polls in the recap year.

    A first choice is a ballot's rank-1 book: the only choice on a standard poll, the top
    pick on a ranked one. A poll counts when it closed in the year (club time zone), wasn't
    canceled, had at least one ballot and has a winner.

    Returns:
        None when the club held fewer than ``MIN_KINGMAKER_POLLS`` such polls, or no current
        member's first choice won at least ``MIN_KINGMAKER_WINS`` of them and at least
        ``MIN_KINGMAKER_WIN_SHARE`` of them.
    """
    from core.models import BookClubPoll, BookClubPollVote, BookClubPollVoteOption, User  # noqa: PLC0415

    start, end = year_window(wrapped.book_club, wrapped.year)
    # Closed only: that's when members can see the ballots (never draft, active or canceled).
    closed = list(
        BookClubPoll.objects.filter(
            book_club=wrapped.book_club,
            status=BookClubPoll.Status.CLOSED,
            poll_closes_at__gte=start,
            poll_closes_at__lt=end,
        ).order_by("poll_closes_at", "pk")
    )
    if len(closed) < MIN_KINGMAKER_POLLS:
        return None

    ballots_by_poll: dict = defaultdict(set)
    for poll_id, user_id in BookClubPollVote.objects.filter(poll__in=closed).values_list("poll_id", "user_id"):
        ballots_by_poll[poll_id].add(user_id)
    with_ballots = [p for p in closed if ballots_by_poll[p.pk]]
    if len(with_ballots) < MIN_KINGMAKER_POLLS:
        return None
    winners = _poll_winners(wrapped.book_club.pk, with_ballots)
    polls = [p for p in with_ballots if p.pk in winners]
    if len(polls) < MIN_KINGMAKER_POLLS:
        return None

    first_choices = BookClubPollVoteOption.objects.filter(vote__poll__in=polls, rank=1).values_list(
        "vote__poll_id", "vote__user_id", "option__book_id"
    )
    won: dict = defaultdict(set)  # user id -> ids of the polls their first choice won
    for poll_id, user_id, book_id in first_choices:
        if winners[poll_id] == book_id:
            won[user_id].add(poll_id)
    wins = Counter({user_id: len(poll_ids) for user_id, poll_ids in won.items()})

    users = User.objects.in_bulk(list(wins))
    eligible = {uid: count for uid, count in wins.items() if uid in users and wrapped.is_current_member(users[uid])}
    most = max(eligible.values(), default=0)
    if most < MIN_KINGMAKER_WINS or most < len(polls) * MIN_KINGMAKER_WIN_SHARE:
        return None
    viewer = wrapped.viewer
    viewer_pk = viewer.pk if viewer is not None else None
    # The viewer first, then everyone else by name (the order names_phrase uses).
    leaders = sorted(
        (users[uid] for uid, count in eligible.items() if count == most),
        key=lambda u: (u.pk != viewer_pk, wrapped.name_for(u).lower()),
    )
    viewer_is_leader = any(u.pk == viewer_pk for u in leaders)
    strip = []
    if len(leaders) == 1 and len(polls) <= MAX_STRIP_POLLS:
        leader_pk = leaders[0].pk
        strip = [p.pk in won[leader_pk] for p in polls]
    return WrappedKingmaker(
        leaders=leaders,
        names=wrapped.names_phrase(leaders),
        wins=most,
        polls=len(polls),
        ballots=sum(len(ballots_by_poll[p.pk]) for p in polls),
        viewer_is_leader=viewer_is_leader,
        viewer_voted=sum(1 for p in polls if viewer_pk in ballots_by_poll[p.pk]),
        viewer_wins=wins.get(viewer_pk, 0) if viewer_pk is not None else 0,
        strip=strip,
    )
