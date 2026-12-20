"""Wrapped: the viewer's reader persona (#758).

Each member who rated at least three of the year's books gets one flattering reader type,
Spotify Wrapped style: the trait where they stand out most from the rest of the club, with
one line of real numbers behind it ("You're The Oracle: within half a star of the club's
rating on 8 of 10 books").

How it's picked:

- Every trait has a test that must be true of the viewer on its own terms (an Oracle really
  did land near the club on most books; a Completionist really did rate nearly every book).
- Among the traits that pass, the one where the viewer sits furthest from everyone else wins.
  "Furthest" is the gap between the viewer and the other members' average, divided by how
  spread out the others are (never by less than a small fixed unit per trait, so a 2-member
  club compares fairly with the one other member).
- Ties go to the first trait in ``TRAITS``. Nothing passes: The Bookworm.

Members who left the club still count among "the others"; the persona is only ever about the
viewer, and the slide names nobody else. Generosity (Tough Critic / Hype Goblin) is left to the
badge on the "Your year" slide, so the two never say the same thing.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from core.services.wrapped import ClubWrapped

# The viewer needs this many rated books from the year before they get a persona.
MIN_PERSONA_BOOKS = 3
# Other members count in a comparison once they rated (or were timed on) this many books.
MIN_OTHER_BOOKS = 2
# "Within half a star" (a point on the 10-point scale): a tenth of the scale.
NEAR_SHARE = 0.1
# The Oracle: near the club on at least half the books, and close on average.
ORACLE_MAX_GAP_SHARE = 0.12
# The Free Spirit: a star or more (2 points) from the club's average, both above and below,
# on at least a third of the books.
FREE_SPIRIT_MIN_GAP_SHARE = 0.2
# The Completionist: rated at least this share of the club's books, more than the others did.
COMPLETIONIST_SHARE = 0.9
# The Tastemaker: their picks averaged at least this share of the scale, above the year's average.
TASTEMAKER_SHARE = 0.7
# The Speed Demon usually rates within this many days of the book starting; the Savorer takes this many or more.
SPEED_DEMON_DAYS = 10
SAVORER_DAYS = 21
# A rating counts toward speed when it came in this long after the book finished, at most.
SPEED_GRACE_DAYS = 3
# The Wildcard's ratings span at least half the scale and spread wide; the Steady Hand's stay close.
WILDCARD_RANGE_SHARE = 0.5
WILDCARD_SPREAD_SHARE = 0.2
STEADY_SPREAD_SHARE = 0.1
STEADY_RANGE_SHARE = 0.3
# Rounding so floating-point noise never decides a tie.
SCORE_DIGITS = 6
# How many other traits show as small chips under the persona.
MAX_RUNNERS_UP = 2
SECONDS_PER_DAY = 86400
SAME = 1e-9


@dataclass(frozen=True)
class Trait:
    """One reader type: its name, icon and the playful line under it."""

    key: str
    name: str
    icon: str
    line: str


TRAITS = (
    Trait("oracle", "The Oracle", "fa-eye", "Want to know what the club will think? Ask you first."),
    Trait("tastemaker", "The Tastemaker", "fa-wand-magic-sparkles", "When you pick, the club reads happy."),
    Trait("completionist", "The Completionist", "fa-list-check", "No book left behind."),
    Trait("speed_demon", "The Speed Demon", "fa-rocket", "Blink and you've rated it."),
    Trait("free_spirit", "The Free Spirit", "fa-feather", "You read to the beat of your own drum."),
    Trait("wildcard", "The Wildcard", "fa-dice", "Never a dull rating."),
    Trait("steady_hand", "The Steady Hand", "fa-anchor", "Hard to rattle, easy to trust."),
    Trait("savorer", "The Savorer", "fa-mug-hot", "Good books deserve to be savored."),
)
BOOKWORM = Trait("bookworm", "The Bookworm", "fa-glasses", "Book after book, there you were.")
TRAITS_BY_KEY = {t.key: t for t in (*TRAITS, BOOKWORM)}


@dataclass(frozen=True)
class WrappedPersona:
    """The viewer's reader type, with the numbers behind it."""

    key: str
    name: str
    icon: str
    line: str
    stat: str
    score: float = 0.0
    runners_up: list[str] = field(default_factory=list)

    @property
    def short_name(self) -> str:
        """The name without its "The", for the big word on the slide ("Oracle")."""
        return self.name.removeprefix("The ")


@dataclass
class _Member:
    """One member's numbers for the year."""

    values: list[float] = field(default_factory=list)
    signed_gaps: list[float] = field(default_factory=list)
    days: list[float] = field(default_factory=list)
    pick_average: float | None = None

    @property
    def gaps(self) -> list[float]:
        """How far each rating sat from the rest of the club's average, either way."""
        return [abs(g) for g in self.signed_gaps]

    @property
    def mean_gap(self) -> float | None:
        return statistics.fmean(self.gaps) if self.signed_gaps else None

    @property
    def spread(self) -> float:
        return statistics.pstdev(self.values) if len(self.values) > 1 else 0.0

    @property
    def usual_days(self) -> float | None:
        return statistics.median(self.days) if self.days else None


@dataclass(frozen=True)
class _Candidate:
    trait: Trait
    score: float
    stat: str


def _fmt(value: float) -> str:
    return f"{value:.1f}"


def _rating_times(wrapped: ClubWrapped) -> dict:
    """When each member rated each of the year's books: {(user id, book id): rated_at or created_at}.

    Ratings added for a book the club had already read (historical ones) don't count.
    """
    from core.models import BookClubRating  # noqa: PLC0415

    rows = BookClubRating.objects.filter(
        book_club=wrapped.book_club,
        book_id__in=[b.book.pk for b in wrapped.books],
        rating__isnull=False,
        is_historical=False,
    ).values_list("rated_by_user_id", "book_id", "rated_at", "created_at")
    return {(user_id, book_id): rated_at or created_at for user_id, book_id, rated_at, created_at in rows}


def _days_to_rate(started: datetime | None, finished: datetime, rated: datetime | None) -> float | None:
    """Days from the book starting to the rating, or None when that says nothing about speed.

    A rating long after the book finished (added later, or imported) isn't a sign of pace.
    """
    if started is None or rated is None:
        return None
    if (rated - finished).total_seconds() > SPEED_GRACE_DAYS * SECONDS_PER_DAY:
        return None
    return max((rated - started).total_seconds() / SECONDS_PER_DAY, 0.0)


def _members(wrapped: ClubWrapped) -> dict:
    """Every rater's numbers, keyed by user id (members who left included)."""
    members: dict = defaultdict(_Member)
    times = _rating_times(wrapped)
    for wrapped_book in wrapped.books:
        total = sum(r.value for r in wrapped_book.ratings)
        count = len(wrapped_book.ratings)
        for rating in wrapped_book.ratings:
            member = members[rating.user.pk]
            member.values.append(rating.value)
            if count > 1:
                member.signed_gaps.append(rating.value - (total - rating.value) / (count - 1))
            days = _days_to_rate(
                wrapped_book.started_at, wrapped_book.finished_at, times.get((rating.user.pk, wrapped_book.book.pk))
            )
            if days is not None:
                member.days.append(days)
    for suggester in wrapped.suggesters:
        members[suggester.user.pk].pick_average = suggester.average
    return members


def _standout(mine: float, others: list[float], unit: float, direction: int) -> float:
    """How far the viewer sits from the others' average, in the trait's direction.

    Divided by how spread out the others are, but never by less than ``unit``.
    """
    if not others:
        return 0.0
    spread = statistics.pstdev(others) if len(others) > 1 else 0.0
    return round(direction * (mine - statistics.fmean(others)) / max(unit, spread), SCORE_DIGITS)


class _Picker:
    """Works out which traits the viewer has and how strongly."""

    def __init__(self, wrapped: ClubWrapped, viewer_id: object, members: dict) -> None:
        self.wrapped = wrapped
        self.viewer_id = viewer_id
        self.scale = wrapped.rating_max
        self.me: _Member = members[viewer_id]
        self.others = [m for uid, m in members.items() if uid != viewer_id]
        self.five_star = self.scale == 5  # noqa: PLR2004

    # --- words -------------------------------------------------------------

    def unit_words(self, value: float) -> str:
        unit = "star" if self.five_star else "point"
        return f"{_fmt(value)} {unit}{'' if math.isclose(value, 1) else 's'}"

    def out_of(self, value: float) -> str:
        return f"{_fmt(value)}/{self.scale}"

    @staticmethod
    def days_words(days: float) -> str:
        whole = round(days)
        return f"{whole} day{'' if whole == 1 else 's'}"

    # --- traits --------------------------------------------------------------

    def candidates(self) -> list[_Candidate]:
        found = [
            self.oracle(),
            self.tastemaker(),
            self.completionist(),
            self.speed_demon(),
            self.free_spirit(),
            self.wildcard(),
            self.steady_hand(),
            self.savorer(),
        ]
        order = {t.key: i for i, t in enumerate(TRAITS)}
        return sorted((c for c in found if c is not None), key=lambda c: (-c.score, order[c.trait.key]))

    def _gap_others(self) -> list[float]:
        return [m.mean_gap for m in self.others if m.mean_gap is not None and len(m.signed_gaps) >= MIN_OTHER_BOOKS]

    def oracle(self) -> _Candidate | None:
        gap = self.me.mean_gap
        if gap is None or len(self.me.gaps) < MIN_PERSONA_BOOKS:
            return None
        near = sum(1 for g in self.me.gaps if g <= self.scale * NEAR_SHARE + SAME)
        if near * 2 < len(self.me.gaps) or gap > self.scale * ORACLE_MAX_GAP_SHARE + SAME:
            return None
        within = "half a star" if self.five_star else "a point"
        stat = f"Your ratings landed within {within} of everyone else's average on {near} of {len(self.me.gaps)} books."
        score = _standout(gap, self._gap_others(), self.scale * 0.05, -1)
        return _Candidate(TRAITS_BY_KEY["oracle"], score, stat)

    def free_spirit(self) -> _Candidate | None:
        """Far from the club both ways: not just harsher or kinder (the critic badge covers that)."""
        gap = self.me.mean_gap
        if gap is None or len(self.me.gaps) < MIN_PERSONA_BOOKS:
            return None
        far = self.scale * FREE_SPIRIT_MIN_GAP_SHARE - SAME
        above = sum(1 for g in self.me.signed_gaps if g >= far)
        below = sum(1 for g in self.me.signed_gaps if g <= -far)
        if not above or not below or (above + below) * 3 < len(self.me.gaps):
            return None
        distance = "a star" if self.five_star else "2 points"
        stat = (
            f"You stood {distance} or more from everyone else's average on {above + below} of "
            f"{len(self.me.gaps)} books: {above} above, {below} below."
        )
        score = _standout(gap, self._gap_others(), self.scale * 0.05, 1)
        return _Candidate(TRAITS_BY_KEY["free_spirit"], score, stat)

    def completionist(self) -> _Candidate | None:
        total = len(self.wrapped.books)
        rated = len(self.me.values)
        if rated < MIN_PERSONA_BOOKS or rated < total * COMPLETIONIST_SHARE - SAME:
            return None
        if rated >= total:
            stat = f"You rated all {total} of the club's books this year."
        else:
            stat = f"You rated {rated} of the club's {total} books this year."
        others = [len(m.values) / total for m in self.others if len(m.values) >= MIN_OTHER_BOOKS]
        if others and rated / total <= statistics.fmean(others) + SAME:
            return None  # everyone rated about as much: nothing to single out
        score = _standout(rated / total, others, 0.1, 1)
        return _Candidate(TRAITS_BY_KEY["completionist"], score, stat)

    def tastemaker(self) -> _Candidate | None:
        mine = self.me.pick_average
        rated = [r.value for b in self.wrapped.books for r in b.ratings]
        if mine is None or not rated:
            return None
        year_average = statistics.fmean(rated)
        if mine < self.scale * TASTEMAKER_SHARE - SAME or mine <= year_average + SAME:
            return None
        picks = next((s.books for s in self.wrapped.suggesters if s.user.pk == self.viewer_id), 1)
        subject = "Your pick" if picks == 1 else f"Your {picks} picks"
        stat = (
            f"{subject} averaged {self.out_of(mine)} with the club. "
            f"The year's books averaged {self.out_of(year_average)}."
        )
        others = [m.pick_average for m in self.others if m.pick_average is not None] or [year_average]
        score = _standout(mine, others, self.scale * 0.05, 1)
        return _Candidate(TRAITS_BY_KEY["tastemaker"], score, stat)

    def _speed_others(self) -> list[float]:
        return [m.usual_days for m in self.others if m.usual_days is not None and len(m.days) >= MIN_OTHER_BOOKS]

    def _speed(self, *, fast: bool) -> _Candidate | None:
        mine = self.me.usual_days
        if mine is None or len(self.me.days) < MIN_PERSONA_BOOKS:
            return None
        others = self._speed_others()
        others_usual = statistics.median(others) if others else None
        if fast:
            ok = mine <= SPEED_DEMON_DAYS and (others_usual is None or mine < others_usual - SAME)
        else:
            ok = mine >= SAVORER_DAYS and (others_usual is None or mine > others_usual + SAME)
        if not ok:
            return None
        if fast:
            when = (
                "the same day the club started it"
                if round(mine) == 0
                else f"{self.days_words(mine)} after the club started it"
            )
            stat = f"You usually rated a book {when}."
            if others_usual is not None:
                stat += f" The rest of the club took about {self.days_words(others_usual)}."
        else:
            stat = f"You usually took {self.days_words(mine)} from a book's start to your rating."
            if others_usual is not None:
                stat += f" The rest of the club took about {self.days_words(others_usual)}."
        log_others = [math.log2(d + 1) for d in others]
        score = _standout(math.log2(mine + 1), log_others, 0.5, -1 if fast else 1)
        key = "speed_demon" if fast else "savorer"
        return _Candidate(TRAITS_BY_KEY[key], score, stat)

    def speed_demon(self) -> _Candidate | None:
        return self._speed(fast=True)

    def savorer(self) -> _Candidate | None:
        return self._speed(fast=False)

    def _spread_others(self) -> list[float]:
        return [m.spread for m in self.others if len(m.values) >= MIN_OTHER_BOOKS]

    def wildcard(self) -> _Candidate | None:
        values = self.me.values
        if len(values) < MIN_PERSONA_BOOKS:
            return None
        low, high = min(values), max(values)
        if (
            high - low < self.scale * WILDCARD_RANGE_SHARE - SAME
            or self.me.spread < self.scale * WILDCARD_SPREAD_SHARE - SAME
        ):
            return None
        stat = f"Your ratings ran all the way from {_fmt(low)} to {self.out_of(high)}."
        score = _standout(self.me.spread, self._spread_others(), self.scale * 0.05, 1)
        return _Candidate(TRAITS_BY_KEY["wildcard"], score, stat)

    def steady_hand(self) -> _Candidate | None:
        values = self.me.values
        if len(values) < MIN_PERSONA_BOOKS:
            return None
        low, high = min(values), max(values)
        if (
            self.me.spread > self.scale * STEADY_SPREAD_SHARE + SAME
            or high - low > self.scale * STEADY_RANGE_SHARE + SAME
        ):
            return None
        if math.isclose(low, high):
            stat = f"You gave every book a {self.out_of(low)}."
        else:
            stat = f"Every rating you gave sat between {_fmt(low)} and {self.out_of(high)}."
        score = _standout(self.me.spread, self._spread_others(), self.scale * 0.05, -1)
        return _Candidate(TRAITS_BY_KEY["steady_hand"], score, stat)


def persona_for(wrapped: ClubWrapped) -> WrappedPersona | None:
    """The viewer's reader persona, or None when they rated fewer than three of the year's books.

    Worked out once per recap and kept on it.
    """
    cache = vars(wrapped)
    if "_persona" not in cache:
        cache["_persona"] = _build(wrapped)
    return cache["_persona"]


def _build(wrapped: ClubWrapped) -> WrappedPersona | None:
    viewer = wrapped.viewer
    if viewer is None or not wrapped.books:
        return None
    members = _members(wrapped)
    if len(members.get(viewer.pk, _Member()).values) < MIN_PERSONA_BOOKS:
        return None
    picker = _Picker(wrapped, viewer.pk, members)
    ranked = picker.candidates()
    if not ranked:
        count = len(picker.me.values)
        return WrappedPersona(
            key=BOOKWORM.key,
            name=BOOKWORM.name,
            icon=BOOKWORM.icon,
            line=BOOKWORM.line,
            stat=f"You rated {count} books with the club this year.",
        )
    top, rest = ranked[0], ranked[1:]
    return WrappedPersona(
        key=top.trait.key,
        name=top.trait.name,
        icon=top.trait.icon,
        line=top.trait.line,
        stat=top.stat,
        score=top.score,
        runners_up=[c.trait.name for c in rest[:MAX_RUNNERS_UP]],
    )
