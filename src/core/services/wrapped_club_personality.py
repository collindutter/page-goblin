"""The club's personality, for Wrapped's closing slide (#759).

Each personality is one trait of the club's year, read from numbers Wrapped already has:
how high the club rated (Hype Squad / the Tribunal), how far apart members' ratings sat on
the same book (Debate Club / Hive Mind), how many members rated each book (Ride-or-Die Crew
/ Free-Range Flock), how long a book stayed current (Speed-Reading Club / Marathon Club)
and how many books the club finished (Bookworm Colony).

Every trait has a bar it must clear and a "full marks" value. Its strength is how far past
the bar the club went, as a share of the way to full marks (capped at 1). The strongest
trait wins; ties go to the order of ``TRAITS``. A club that clears no bar is a Steady Shelf.
The slide names nobody, and members who left keep counting like everyone else.
"""

from __future__ import annotations

import itertools
import statistics
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.services.wrapped import ClubWrapped, WrappedBook

# A club needs at least this many rated books before it gets a personality.
MIN_RATED_BOOKS = 2
# Rating-gap traits need this many books that two or more members rated.
MIN_SHARED_BOOKS = 2
# "How many of you rated each book" only says something with three or more members.
MIN_PARTICIPATION_MEMBERS = 3
# Pace traits need this many books with a reading period of at least MIN_READING_DAYS.
MIN_PACED_BOOKS = 2
# A book set and closed within a day was most likely logged after the club read it.
MIN_READING_DAYS = 2
# Shares of the scale: 3.7 stars (7.4 points) and up is a Hype Squad; 3.1 stars and down, the Tribunal.
HYPE_BAR, HYPE_FULL = 0.74, 0.90
TRIBUNAL_BAR, TRIBUNAL_FULL = 0.62, 0.44
# Shares of the scale: any two members 0.8 stars (1.6 points) apart per book or more is a Debate
# Club; 0.6 stars (1.2 points) or less is a Hive Mind.
DEBATE_BAR, DEBATE_FULL = 0.16, 0.36
HIVE_BAR, HIVE_FULL = 0.12, 0.0
# Share of the club that rated each book, on average.
RIDE_OR_DIE_BAR, RIDE_OR_DIE_FULL = 0.80, 1.0
FREE_RANGE_BAR, FREE_RANGE_FULL = 0.60, 0.30
# Median days from setting a book to finishing it.
SPEED_BAR, SPEED_FULL = 28, 10
MARATHON_BAR, MARATHON_FULL = 42, 100
# Books finished in the year.
BOOKWORM_BAR, BOOKWORM_FULL = 10, 20
# Club names longer than this are cut at a word, so "is" always shows after them.
MAX_CLUB_NAME = 60
# Runner-up traits shown as "Also" chips.
MAX_ALSO = 2
# The Debate Club line counts meetings once there were at least this many.
MIN_MEETINGS_LINE = 2
# Clubs on this scale rate in stars; the others in points.
STAR_SCALE_MAX = 5
# Gaps under this show as 0.0, so the Hive Mind line says you agreed on every book.
PERFECT_AGREEMENT = 0.05
# A value this close to a bar counts as on it (shares come from float division).
EPSILON = 1e-9

DEBATE = "debate"
HIVE = "hive"
HYPE = "hype"
TRIBUNAL = "tribunal"
RIDE_OR_DIE = "ride_or_die"
FREE_RANGE = "free_range"
SPEED = "speed"
MARATHON = "marathon"
BOOKWORM = "bookworm"
STEADY = "steady"

# Tie order: the traits about how the club rated come first, since they're the most personal.
TRAITS = (DEBATE, HIVE, HYPE, TRIBUNAL, RIDE_OR_DIE, FREE_RANGE, SPEED, MARATHON, BOOKWORM)

# key: (name with its article, short name for chips, Font Awesome icon)
NAMES = {
    DEBATE: ("a Debate Club", "Debate Club", "fa-comments"),
    HIVE: ("a Hive Mind", "Hive Mind", "fa-brain"),
    HYPE: ("a Hype Squad", "Hype Squad", "fa-fire"),
    TRIBUNAL: ("the Tribunal", "The Tribunal", "fa-gavel"),
    RIDE_OR_DIE: ("a Ride-or-Die Crew", "Ride-or-Die Crew", "fa-handshake"),
    FREE_RANGE: ("a Free-Range Flock", "Free-Range Flock", "fa-feather"),
    SPEED: ("a Speed-Reading Club", "Speed-Reading Club", "fa-bolt"),
    MARATHON: ("a Marathon Club", "Marathon Club", "fa-hourglass-half"),
    BOOKWORM: ("a Bookworm Colony", "Bookworm Colony", "fa-book"),
    STEADY: ("a Steady Shelf", "Steady Shelf", "fa-mug-hot"),
}


@dataclass(frozen=True)
class PersonalityTrait:
    """A runner-up trait, shown as a small chip."""

    key: str
    name: str
    icon: str


@dataclass(frozen=True)
class ClubPersonality:
    """What the closing slide says about the club."""

    key: str
    club_name: str
    title: str
    name: str
    icon: str
    line: str
    stat_value: str
    stat_label: str
    also: list[PersonalityTrait]

    @property
    def title_words(self) -> list[str]:
        """The title split into words, so the slide never breaks "Ride-or-Die" at a hyphen."""
        return self.title.split()


@dataclass(frozen=True)
class ClubMeasures:
    """The numbers the personality is read from; None where there's too little to say."""

    rating_max: int
    books: int
    average: float | None
    gap: float | None
    participation: float | None
    median_days: float | None


def _pair_gap(book: WrappedBook) -> float:
    """How far apart any two ratings of one book sit, on average."""
    pairs = list(itertools.combinations((r.value for r in book.ratings), 2))
    return statistics.fmean(abs(a - b) for a, b in pairs)


def measure(wrapped: ClubWrapped) -> ClubMeasures | None:
    """Read the club's year into the numbers the traits use; None under two rated books."""
    rated = wrapped.rated_books
    if len(rated) < MIN_RATED_BOOKS:
        return None
    shared = [b for b in rated if len(b.ratings) >= MIN_SHARED_BOOKS]
    # Everyone who belongs now or rated a book this year, so members who left still count.
    people = set(wrapped.member_ids) | {r.user.pk for b in rated for r in b.ratings}
    paced = [b.days_reading for b in wrapped.books if (b.days_reading or 0) >= MIN_READING_DAYS]
    return ClubMeasures(
        rating_max=wrapped.rating_max,
        books=len(wrapped.books),
        average=statistics.fmean(r.value for b in rated for r in b.ratings),
        gap=statistics.fmean(_pair_gap(b) for b in shared) if len(shared) >= MIN_SHARED_BOOKS else None,
        participation=(
            statistics.fmean(len({r.user.pk for r in b.ratings}) / len(people) for b in rated)
            if len(people) >= MIN_PARTICIPATION_MEMBERS
            else None
        ),
        median_days=statistics.median(d for d in paced if d is not None) if len(paced) >= MIN_PACED_BOOKS else None,
    )


def _strength(value: float | None, bar: float, full: float) -> float | None:
    """How far past ``bar`` toward ``full`` a value sits (0 at the bar, capped at 1); None short of the bar.

    ``full`` below ``bar`` means lower is stronger.
    """
    if value is None:
        return None
    share = (value - bar) / (full - bar)
    if share < -EPSILON:
        return None
    return min(max(share, 0.0), 1.0)


def strengths(m: ClubMeasures) -> dict[str, float]:
    """Every trait the club clears the bar for, with its strength."""
    top = m.rating_max
    average = m.average / top if m.average is not None else None
    gap = m.gap / top if m.gap is not None else None
    found = {
        DEBATE: _strength(gap, DEBATE_BAR, DEBATE_FULL),
        HIVE: _strength(gap, HIVE_BAR, HIVE_FULL),
        HYPE: _strength(average, HYPE_BAR, HYPE_FULL),
        TRIBUNAL: _strength(average, TRIBUNAL_BAR, TRIBUNAL_FULL),
        RIDE_OR_DIE: _strength(m.participation, RIDE_OR_DIE_BAR, RIDE_OR_DIE_FULL),
        FREE_RANGE: _strength(m.participation, FREE_RANGE_BAR, FREE_RANGE_FULL),
        SPEED: _strength(m.median_days, SPEED_BAR, SPEED_FULL),
        MARATHON: _strength(m.median_days, MARATHON_BAR, MARATHON_FULL),
        BOOKWORM: _strength(m.books, BOOKWORM_BAR, BOOKWORM_FULL),
    }
    return {key: value for key, value in found.items() if value is not None}


def short_club_name(name: str) -> str:
    """The club's name, cut at a word with an ellipsis when it's longer than MAX_CLUB_NAME."""
    name = " ".join(name.split())
    if len(name) <= MAX_CLUB_NAME:
        return name
    cut = name[: MAX_CLUB_NAME - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-&") + "…"


def _number(value: float) -> str:
    """One decimal place, as the other slides show ratings."""
    return f"{value:.1f}"


def _copy(key: str, m: ClubMeasures, meetings: int) -> tuple[str, str, str]:
    """The playful line, the stat and the stat's label for a personality."""
    unit = "stars" if m.rating_max == STAR_SCALE_MAX else "points"
    gap = (f"{_number(m.gap or 0)} {unit}", "apart per book, on average")
    average = (f"{_number(m.average or 0)}/{m.rating_max}", "club average rating")
    share = (f"{round((m.participation or 0) * 100)}%", "of the club rated each book, on average")
    days = round(m.median_days or 0)
    pace = (f"{days} day{'s' if days != 1 else ''}", "from pick to finish on a typical book")
    books = str(m.books)
    debate = (
        f"You agreed on almost nothing, and still showed up for {meetings} meetings."
        if meetings >= MIN_MEETINGS_LINE
        else "You agreed on almost nothing, and kept coming back for more."
    )
    hive = (
        "Great minds read alike. You agreed on every single book."
        if (m.gap or 0) < PERFECT_AGREEMENT
        else "Great minds read alike. You barely disagreed all year."
    )
    copy = {
        DEBATE: (debate, *gap),
        HIVE: (hive, *gap),
        HYPE: ("You loved almost everything you read. Authors, take note.", *average),
        TRIBUNAL: ("Every book stood trial, and the bar was high.", *average),
        RIDE_OR_DIE: ("Nobody got left behind. Just about everyone rated every book.", *share),
        FREE_RANGE: ("Everyone read their own way, and that's the whole point.", *share),
        SPEED: ("Blink and you missed a book. You tore through them.", *pace),
        MARATHON: ("No rushing here. You took your time and savored every book.", *pace),
        BOOKWORM: ("More than a book a month. Your shelves are begging for mercy.", books, "books finished"),
        STEADY: ("No drama, no rush. Just good books and good company, all year long.", books, "books read together"),
    }
    return copy[key]


def build_club_personality(wrapped: ClubWrapped) -> ClubPersonality | None:
    """The club's personality, or None when it rated fewer than two books."""
    m = measure(wrapped)
    if m is None:
        return None
    found = strengths(m)
    ranked = sorted(found, key=lambda key: (-found[key], TRAITS.index(key)))
    key = ranked[0] if ranked else STEADY
    title, name, icon = NAMES[key]
    line, stat_value, stat_label = _copy(key, m, wrapped.meetings_held)
    also = [PersonalityTrait(key=k, name=NAMES[k][1], icon=NAMES[k][2]) for k in ranked[1 : 1 + MAX_ALSO]]
    return ClubPersonality(
        key=key,
        club_name=short_club_name(wrapped.book_club.name),
        title=title,
        name=name,
        icon=icon,
        line=line,
        stat_value=stat_value,
        stat_label=stat_label,
        also=also,
    )
