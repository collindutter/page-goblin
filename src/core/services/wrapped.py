"""PageGoblin Wrapped: a club's year in review (#288).

Everything here is computed from data the app already keeps. A book counts toward a
year when the club finished it that year (its current-book history entry closed in
that year). A member "read" a book when they rated it; a reading-progress row without
a rating counts toward pages read in proportion to the progress.

Ratings are normalized to the club's current rating scale, the same way the club
stats page does it, so members who rate on a different scale compare fairly.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from core.stickers import FIRST_RATING

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.models import Book, BookClub, BookClubCurrentBookHistory, BookClubRating, User

# When more members than this tie for an award, the line gives a count instead of names.
MAX_TIED_NAMES = 3
# Where a line has room for a list of names (the page-turner callout), name up to this many
# before rolling the rest into "and N others".
MAX_LISTED_NAMES = 4
# A book only counts as divisive when its highest and lowest ratings sit at least this
# share of the scale apart: 1.5 stars on a 5-star scale, 3 points on a 10-point scale.
DIVISIVE_GAP_SHARE = 0.3
# Averages closer than this are the same number (they come from float division).
SAME_AVERAGE = 1e-9

# Divisive slide: ratings whose dots would overlap share one stacked column, so every
# rating stays visible. The gaps are shares of the track, a little over one dot's width
# on a 375pt phone (2rem dots, or 1.6rem once there are more than MAX_FULL_SIZE_DOTS).
DOT_COLUMN_GAP = 10.0
SMALL_DOT_COLUMN_GAP = 8.0
MAX_FULL_SIZE_DOTS = 6
# A column shows at most this many marks; past it, the rest fold into one "+N" mark.
MAX_STACKED_DOTS = 4
# Dots sit between these percents of the track so the ends don't hang past its edges.
DOT_MIN_PERCENT = 4.0
DOT_MAX_PERCENT = 96.0

# A member needs this many books where someone else also rated to get a critic title.
MIN_CRITIC_BOOKS = 2
# Two members need this many books they both rated to count as taste twins (or opposites).
MIN_SHARED_BOOKS = 2
# How far (as a share of the scale's maximum) a member's ratings must sit from the
# group's before they count as harsh or generous. 0.05 is a quarter star on a 5-star scale.
CRITIC_THRESHOLD_SHARE = 0.05
# Rough thickness of one printed page: a sheet is about 0.1 mm and holds two pages.
INCHES_PER_PAGE = 0.002
INCHES_PER_FOOT = 12
# A goblin stands about three feet tall, which is all the stack slide needs to know.
GOBLIN_HEIGHT_FEET = 3
# Spine heights on the bookshelf slide, as percents of the tallest spine.
SPINE_MIN_HEIGHT = 55
SPINE_DEFAULT_HEIGHT = 75
# The critics and best-taste lists show every member up to this many rows. Longer lists
# show the top and bottom few plus the viewer, with a "N more" line for the rest, so the
# slide still fits a small phone. The full lists stay on ClubWrapped.critics/suggesters.
MAX_LIST_ROWS = 6
# In January the recap still shows the year that just ended.
JANUARY = 1
DECEMBER = 12


def feature_visible(flag_enabled: bool, user: object) -> bool:  # noqa: FBT001
    """Return True when a flagged feature should show for this user.

    A feature behind a deployment flag shows to everyone once its flag is on, and to
    staff and superusers before that, so it can be checked on production first.
    """
    return flag_enabled or bool(getattr(user, "is_staff", False) or getattr(user, "is_superuser", False))


def is_wrapped_visible(user: object) -> bool:
    """Return True when PageGoblin Wrapped should show for this user (``WRAPPED_ENABLED``)."""
    return feature_visible(settings.WRAPPED_ENABLED, user)


def wrapped_today(book_club: BookClub | None = None) -> date:
    """Today, for deciding which recap is open and whether it's Wrapped season (tests pin it).

    With a club, today in the club's time zone (``club_time_zone``), so the season and the
    default year flip at the same moment for every member, whatever their own time zone.
    """
    if book_club is None:
        return timezone.localdate()
    return timezone.localdate(timezone=club_time_zone(book_club))


def club_wrapped_today(book_club: BookClub) -> date:
    """Today in ``book_club``'s time zone, for its banner, default year and recap pages."""
    return wrapped_today(book_club)


def default_wrapped_year(today: date | None = None) -> int:
    """Return the year a recap should show today: last year in January, else this year."""
    today = today or wrapped_today()
    return today.year - 1 if today.month == JANUARY else today.year


def wrapped_closes_on(year: int) -> date:
    """The last day members can see the recap of ``year``: ``WRAPPED_CLOSES_ON`` the next January."""
    month, day = settings.WRAPPED_CLOSES_ON
    return date(year + 1, month, day)


def is_wrapped_season(today: date | None = None) -> bool:
    """Return True from December 1 through the closing day in January, when Wrapped is open."""
    today = today or wrapped_today()
    if today.month == DECEMBER:
        return True
    return today <= wrapped_closes_on(today.year - 1)


def can_open_wrapped(user: object, year: int, today: date | None = None) -> bool:
    """Return True when ``user`` may open the recap of ``year`` today.

    Members get this season's recap only, from December 1 until it closes. Staff and
    superusers can open any year at any time, so it can still be checked after it closes.
    """
    if getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
        return True
    today = today or wrapped_today()
    return is_wrapped_visible(user) and is_wrapped_season(today) and year == default_wrapped_year(today)


def wrapped_has_closed(user: object, year: int, today: date | None = None) -> bool:
    """Return True when ``user`` can't open the recap of ``year`` only because it has closed.

    That's a past or current year's recap outside its season, while Wrapped is on for them.
    Members who open an old or shared link then get a friendly "closed" page, not a 404.
    """
    today = today or wrapped_today()
    return is_wrapped_visible(user) and year <= today.year and not can_open_wrapped(user, year, today)


def clubs_with_wrapped_ready(user: object, clubs: list, today: date | None = None) -> list:
    """The clubs in ``clubs`` whose recap ``user`` can open right now (for the home screen).

    Each club's season goes by its own time zone. Empty outside the season, while the flag
    hides Wrapped from this user, or when no club finished a book that year.
    """
    if not is_wrapped_visible(user):
        return []
    if today is None:
        # Clubs' time zones put their dates within a day of ours, so skip the per-club look
        # when Wrapped is closed a day either side of today.
        rough = wrapped_today()
        if not any(is_wrapped_season(rough + timedelta(days=shift)) for shift in (-1, 0, 1)):
            return []
    ready = []
    for club in clubs:
        club_today = today or club_wrapped_today(club)
        year = default_wrapped_year(club_today)
        if can_open_wrapped(user, year, club_today) and club.has_wrapped(year):
            ready.append(club)
    return ready


@dataclass(frozen=True)
class WrappedRating:
    """One member's rating of one book, on the club's scale."""

    user: User
    value: float


@dataclass(frozen=True)
class WrappedBook:
    """A book the club finished during the year, with its rating summary."""

    book: Book
    finished_at: datetime
    started_at: datetime | None
    suggested_by: User | None
    ratings: list[WrappedRating]
    rating_max: int = 5

    @property
    def average(self) -> float | None:
        """Mean rating on the club's scale, or None when nobody rated it."""
        if not self.ratings:
            return None
        return statistics.fmean(r.value for r in self.ratings)

    @property
    def spread(self) -> float | None:
        """Population standard deviation of the ratings; None with fewer than two."""
        if len(self.ratings) < MIN_SHARED_BOOKS:
            return None
        return statistics.pstdev(r.value for r in self.ratings)

    @property
    def highest(self) -> WrappedRating | None:
        """The highest rating (first rater wins ties)."""
        return max(self.ratings, key=lambda r: r.value) if self.ratings else None

    @property
    def lowest(self) -> WrappedRating | None:
        """The lowest rating (first rater wins ties)."""
        return min(self.ratings, key=lambda r: r.value) if self.ratings else None

    @property
    def lowest_ratings(self) -> list[WrappedRating]:
        """Every rating tied for the lowest."""
        low = self.lowest
        return [r for r in self.ratings if low and math.isclose(r.value, low.value)]

    @property
    def highest_ratings(self) -> list[WrappedRating]:
        """Every rating tied for the highest."""
        high = self.highest
        return [r for r in self.ratings if high and math.isclose(r.value, high.value)]

    @property
    def rating_points(self) -> list[tuple[WrappedRating, int]]:
        """Each rating with its position along the scale as a whole percent, lowest first."""
        return [(r, round(r.value / self.rating_max * 100)) for r in sorted(self.ratings, key=lambda r: r.value)]

    @property
    def days_reading(self) -> int | None:
        """Whole days the book was the club's current book."""
        if self.started_at is None:
            return None
        return max((self.finished_at - self.started_at).days, 0)


@dataclass(frozen=True)
class WrappedReader:
    """How much one member read during the year."""

    user: User
    books_read: int
    pages_read: int


@dataclass(frozen=True)
class WrappedCritic:
    """How one member's ratings compare with the rest of the club.

    ``offset`` is the average of (their rating - the mean of everyone else's rating)
    over books where someone else also rated. Negative means harsher than the group.
    """

    user: User
    offset: float
    books_compared: int
    title: str
    is_viewer: bool
    bar_percent: int = 0


@dataclass(frozen=True)
class WrappedMatch:
    """How closely the viewer's ratings track another member's."""

    user: User
    average_difference: float
    shared_books: int


@dataclass(frozen=True)
class WrappedSuggester:
    """A member whose suggestions the club read during the year."""

    user: User
    books: int
    average: float | None


@dataclass(frozen=True)
class WrappedYou:
    """The viewer's own year in the club."""

    books_read: int
    pages_read: int
    average: float | None
    favorite: WrappedBook | None
    favorite_rating: float | None
    critic: WrappedCritic | None
    taste_twin: WrappedMatch | None
    opposite: WrappedMatch | None
    first_to_rate: int


@dataclass(frozen=True)
class WrappedDot:
    """One rating drawn on the divisive slide's scale."""

    user: User
    value: float
    name: str
    label: str
    is_you: bool


@dataclass(frozen=True)
class WrappedDotColumn:
    """Ratings close enough to share one spot on the scale, stacked bottom to top.

    The viewer's dot is always last, so it sits on top. ``shown`` is what fits in the
    stack; ``hidden_count`` ratings fold into a "+N" mark (they stay in screen-reader text).
    """

    percent: int
    dots: list[WrappedDot]

    @property
    def shown(self) -> list[WrappedDot]:
        """The dots drawn in the stack, viewer last."""
        if len(self.dots) <= MAX_STACKED_DOTS:
            return self.dots
        return self.dots[-(MAX_STACKED_DOTS - 1) :]

    @property
    def hidden_count(self) -> int:
        """How many ratings the "+N" mark stands for."""
        return len(self.dots) - len(self.shown)

    @property
    def height(self) -> int:
        """Marks in the stack, counting the "+N" mark."""
        return len(self.shown) + (1 if self.hidden_count else 0)


@dataclass(frozen=True)
class WrappedScale:
    """Every rating of the divisive book, grouped into columns along the scale."""

    columns: list[WrappedDotColumn]
    small: bool

    @property
    def stack_height(self) -> int:
        """The tallest column, in marks."""
        return max((c.height for c in self.columns), default=0)


@dataclass
class ClubWrapped:
    """A club's year in review."""

    book_club: BookClub
    year: int
    rating_max: int
    member_count: int
    books: list[WrappedBook] = field(default_factory=list)
    readers: list[WrappedReader] = field(default_factory=list)
    critics: list[WrappedCritic] = field(default_factory=list)
    suggesters: list[WrappedSuggester] = field(default_factory=list)
    you: WrappedYou | None = None
    meetings_held: int = 0
    stickers_earned: int = 0
    first_to_rate_leaders: list[User] = field(default_factory=list)
    first_to_rate_most: int = 0
    viewer: User | None = None
    names: dict = field(default_factory=dict)
    member_ids: set = field(default_factory=set)

    # --- names -----------------------------------------------------------------

    def is_current_member(self, user: User) -> bool:
        """True when ``user`` still belongs to the club.

        Members who left keep counting in every average, but Wrapped doesn't name them as a winner.
        """
        return not self.member_ids or user.pk in self.member_ids

    def name_for(self, user: User) -> str:
        """What to call a member: first name, full name when two share one, else username."""
        return self.names.get(user.pk) or _display_name(user)

    def _viewer_first(self, users: list[User]) -> list[User]:
        """Order tied members for a line: the viewer first, then everyone else by name."""
        viewer_pk = self.viewer.pk if self.viewer is not None else None
        return sorted(users, key=lambda u: (u.pk != viewer_pk, self.name_for(u).lower()))

    def names_phrase(self, users: list[User], you: str = "You") -> str:
        """Name tied members as a phrase: "You", "You and Chelsea", "Chelsea, Ethan and Sam", or "4 of you".

        The viewer comes first, then everyone else by name (see ``_viewer_first``).
        """
        if len(users) > MAX_TIED_NAMES:
            return f"{len(users)} of you"
        viewer_pk = self.viewer.pk if self.viewer is not None else None
        names = [you if u.pk == viewer_pk else self.name_for(u) for u in self._viewer_first(users)]
        if len(names) <= 1:
            return "".join(names)
        return f"{', '.join(names[:-1])} and {names[-1]}"

    def names_list(self, users: list[User], you: str = "You", limit: int = MAX_LISTED_NAMES) -> str:
        """Name tied members even when there are many: "You, Chelsea and Sam" or "You, Chelsea, Dana and 3 others".

        Up to ``limit`` people are all named. Past that, the first ``limit - 1`` are named and
        the rest become "and N others", so the line never ends in "and 1 other".
        """
        viewer_pk = self.viewer.pk if self.viewer is not None else None
        names = [you if u.pk == viewer_pk else self.name_for(u) for u in self._viewer_first(users)]
        if len(names) > limit:
            shown = max(limit - 1, 1)
            names = [*names[:shown], f"{len(names) - shown} others"]
        if len(names) <= 1:
            return "".join(names)
        return f"{', '.join(names[:-1])} and {names[-1]}"

    # --- books -----------------------------------------------------------------

    @property
    def has_data(self) -> bool:
        """True when the club finished at least one book that year."""
        return bool(self.books)

    @property
    def books_with_pages(self) -> list[WrappedBook]:
        """Books that have a known page count."""
        return [b for b in self.books if b.book.page_count]

    @property
    def books_missing_pages(self) -> int:
        """How many finished books have no page count."""
        return len(self.books) - len(self.books_with_pages)

    @property
    def book_pages(self) -> int:
        """Pages across every finished book (each book counted once)."""
        return sum(b.book.page_count or 0 for b in self.books)

    @property
    def club_pages_read(self) -> int:
        """Pages read by all members together."""
        return sum(r.pages_read for r in self.readers)

    @property
    def stack_height_feet(self) -> float:
        """How tall the club's combined pages would stand as one stack, in feet."""
        return self.club_pages_read * INCHES_PER_PAGE / INCHES_PER_FOOT

    @property
    def top_readers(self) -> list[WrappedReader]:
        """Everyone tied for the most pages read among members who rated a book, the viewer first.

        Someone with only reading progress (no ratings) can't be the page-turner, but they
        don't hide the callout for everyone who did rate. Members who left aren't named
        (their pages still count toward the club's total).
        """
        rated = [r for r in self.readers if r.books_read and self.is_current_member(r.user)]
        if not rated:
            return []
        most = max(r.pages_read for r in rated)
        tied = {r.user.pk: r for r in rated if r.pages_read == most}
        return [tied[u.pk] for u in self._viewer_first([r.user for r in tied.values()])]

    @property
    def top_reader(self) -> WrappedReader | None:
        """The first of the members who read the most pages."""
        top = self.top_readers
        return top[0] if top else None

    @property
    def page_turner_names(self) -> str:
        """Who read the most pages, by name: "You", "Chelsea and Ethan", or "You, Chelsea, Dana and 2 others"."""
        return self.names_list([r.user for r in self.top_readers])

    def _end_names(self, ratings: list[WrappedRating]) -> str:
        """Name the members tied at one end of the divisive scale, leaving out members who left.

        When only members who left hold that end, the line says so without naming them
        ("A former member"), so the score beside it stays the one the dots show.
        """
        current = [r.user for r in ratings if self.is_current_member(r.user)]
        if current:
            return self.names_phrase(current)
        if len(ratings) == 1:
            return "A former member"
        return f"{len(ratings)} former members"

    @property
    def divisive_low_names(self) -> str:
        """Everyone still in the club who gave the divisive book its lowest rating ("Hated it")."""
        book = self.most_divisive_book
        return self._end_names(book.lowest_ratings) if book else ""

    @property
    def divisive_high_names(self) -> str:
        """Everyone still in the club who gave the divisive book its highest rating ("Loved it")."""
        book = self.most_divisive_book
        return self._end_names(book.highest_ratings) if book else ""

    @property
    def divisive_scale(self) -> WrappedScale | None:
        """Every rating of the divisive book, laid out so no dot hides another."""
        book = self.most_divisive_book
        if book is None:
            return None
        return build_scale(book.ratings, book.rating_max, self.viewer, self.name_for)

    @property
    def rated_books(self) -> list[WrappedBook]:
        """Finished books with at least one rating."""
        return [b for b in self.books if b.ratings]

    def _ranked_pool(self) -> list[WrappedBook]:
        """Books to crown favorite and least favorite from.

        Prefers books with at least two ratings so one person's opinion can't win.
        """
        pool = [b for b in self.rated_books if len(b.ratings) >= MIN_SHARED_BOOKS]
        return pool or self.rated_books

    @property
    def favorite_book(self) -> WrappedBook | None:
        """The club's highest-rated book of the year."""
        pool = self._ranked_pool()
        return max(pool, key=lambda b: (b.average or 0, len(b.ratings))) if pool else None

    @property
    def least_favorite_book(self) -> WrappedBook | None:
        """The club's lowest-rated book other than the favorite, when it really rated lower.

        None when every book tied with the favorite, so one book can't be both.
        """
        favorite = self.favorite_book
        if favorite is None:
            return None
        others = [b for b in self._ranked_pool() if b is not favorite]
        if not others:
            return None
        flop = min(others, key=lambda b: (b.average or 0, -len(b.ratings)))
        return flop if (flop.average or 0) < (favorite.average or 0) - SAME_AVERAGE else None

    @property
    def least_favorite_fan(self) -> WrappedRating | None:
        """The highest rating of the least favorite book from someone still in the club.

        Only when it sits above the book's average, for "At least Chelsea liked it". The
        first rater wins ties.
        """
        flop = self.least_favorite_book
        if flop is None or flop.average is None:
            return None
        current = [r for r in flop.ratings if self.is_current_member(r.user)]
        best = max(current, key=lambda r: r.value, default=None)
        return best if best is not None and best.value > flop.average + SAME_AVERAGE else None

    @property
    def most_divisive_book(self) -> WrappedBook | None:
        """The book whose ratings were spread the widest, when the club really disagreed.

        The highest and lowest ratings must sit at least ``DIVISIVE_GAP_SHARE`` of the
        scale apart. A book that isn't already the favorite or least favorite wins when
        one qualifies, so the same book doesn't fill every slide.
        """
        gap = self.rating_max * DIVISIVE_GAP_SHARE - SAME_AVERAGE
        pool = [
            b for b in self.books if b.spread and b.highest and b.lowest and b.highest.value - b.lowest.value >= gap
        ]
        crowned = (self.favorite_book, self.least_favorite_book)
        fresh = [b for b in pool if all(b is not c for c in crowned)]
        pool = fresh or pool
        return max(pool, key=lambda b: b.spread or 0) if pool else None

    @property
    def longest_read(self) -> WrappedBook | None:
        """The book that stayed current the longest."""
        pool = [b for b in self.books if b.days_reading is not None]
        return max(pool, key=lambda b: b.days_reading or 0) if pool else None

    @property
    def quickest_read(self) -> WrappedBook | None:
        """The book the club got through fastest, when it differs from the longest."""
        pool = [b for b in self.books if b.days_reading is not None]
        if len(pool) < MIN_SHARED_BOOKS:
            return None
        return min(pool, key=lambda b: b.days_reading or 0)

    # --- people ----------------------------------------------------------------

    @property
    def harshest_critic(self) -> WrappedCritic | None:
        """The member who rated furthest below the group, when they're a real Tough Critic."""
        return self.critics[0] if self.critics and self.critics[0].title == CRITIC_TOUGH else None

    @property
    def biggest_fan(self) -> WrappedCritic | None:
        """The member who rated furthest above the group, when they're a real Hype Goblin."""
        return self.critics[-1] if self.critics and self.critics[-1].title == CRITIC_FAN else None

    @property
    def best_suggesters(self) -> list[WrappedSuggester]:
        """Everyone tied for the best-rated picks, the viewer first."""
        rated = [s for s in self.suggesters if s.average is not None]
        if not rated:
            return []
        best = max(s.average or 0 for s in rated)
        tied = {s.user.pk: s for s in rated if (s.average or 0) >= best - SAME_AVERAGE}
        return [tied[u.pk] for u in self._viewer_first([s.user for s in tied.values()])]

    @property
    def best_suggester(self) -> WrappedSuggester | None:
        """The first of the members whose picks the club rated highest."""
        best = self.best_suggesters
        return best[0] if best else None

    @property
    def best_taste_names(self) -> str:
        """Who won the best taste award, as a phrase: "You", "You and Chelsea", or "4 of you"."""
        return self.names_phrase([s.user for s in self.best_suggesters])

    @property
    def fastest_raters(self) -> list[User]:
        """Everyone tied for the most first-to-rate stickers on this year's books, the viewer first."""
        return self._viewer_first(self.first_to_rate_leaders)

    @property
    def fastest_rater_names(self) -> str:
        """Who was first to rate most often, mid-sentence: "you", "you and Chelsea", or "4 of you"."""
        return self.names_phrase(self.fastest_raters, you="you")

    @property
    def first_to_rate_leader(self) -> tuple[User, int] | None:
        """The first fastest rater and how many times they rated first."""
        leaders = self.fastest_raters
        return (leaders[0], self.first_to_rate_most) if leaders else None

    @property
    def suggesters_by_average(self) -> list[WrappedSuggester]:
        """Members whose picks the club read, best-rated picks first; unrated picks last."""
        return sorted(
            self.suggesters,
            key=lambda s: (s.average is None, -(s.average or 0), -s.books, s.user.username.lower()),
        )

    @property
    def critics_crowded(self) -> bool:
        """True when the critics list is long enough for one-line rows (every member still shows)."""
        return len(self.critics) > MAX_LIST_ROWS

    @property
    def suggesters_crowded(self) -> bool:
        """True when the best-taste list is long enough for tighter rows (every member still shows)."""
        return len(self.suggesters) > MAX_LIST_ROWS

    # --- presentation helpers -------------------------------------------------

    @property
    def shelf(self) -> list[tuple[WrappedBook, int]]:
        """Books as spines on a shelf: each with a height percent scaled by page count."""
        most = max((b.book.page_count or 0 for b in self.books), default=0)
        spines = []
        for wrapped_book in self.books:
            pages = wrapped_book.book.page_count
            height = (
                SPINE_DEFAULT_HEIGHT
                if not pages or not most
                else round(SPINE_MIN_HEIGHT + (100 - SPINE_MIN_HEIGHT) * pages / most)
            )
            spines.append((wrapped_book, height))
        return spines

    @property
    def stack_height_display(self) -> str:
        """The combined page stack in feet (one decimal) or, under a foot, whole inches."""
        feet = self.stack_height_feet
        if feet >= 1:
            return f"{feet:.1f} feet"
        inches = round(feet * INCHES_PER_FOOT)
        return f"{inches} inch{'es' if inches != 1 else ''}"

    @property
    def stack_taller_than_goblin(self) -> bool:
        """True when the stack would stand taller than a (three-foot) goblin."""
        return self.stack_height_feet >= GOBLIN_HEIGHT_FEET

    @property
    def club_life(self) -> bool:
        """True when there's anything for the "club life" slide."""
        return bool(self.meetings_held or self.stickers_earned or self.longest_read)

    # --- slides added Dec 20 (each one's logic lives in its own module) --------

    @property
    def persona(self) -> object | None:
        """The viewer's reader persona, for the "your reader persona" slide and share picture."""
        from core.services.wrapped_persona import persona_for  # noqa: PLC0415

        return persona_for(self)

    @property
    def hot_take(self) -> object | None:
        """The rating that stood furthest from everyone else's, for the "hot take" slide.

        A ``WrappedHotTake`` or None; the rule is in ``core.services.wrapped_hot_take``.
        """
        from core.services.wrapped_hot_take import find_hot_take  # noqa: PLC0415

        return find_hot_take(self)

    @property
    def rivalry(self) -> object | None:
        """The two members who rated furthest apart, for the "rivalry of the year" slide."""
        from core.services.wrapped_rivalry import build_rivalry  # noqa: PLC0415

        return build_rivalry(self)

    @property
    def kingmaker(self) -> object | None:
        """Whose first choice won the most polls, for the "kingmaker" slide."""
        from core.services.wrapped_kingmaker import kingmaker_for  # noqa: PLC0415

        return kingmaker_for(self)

    @property
    def club_personality(self) -> object | None:
        """The club's personality, for the closing "club personality" slide."""
        from core.services.wrapped_club_personality import build_club_personality  # noqa: PLC0415

        return build_club_personality(self)

    @property
    def slides(self) -> list[str]:
        """The slides to show, in order. Slides without data are left out."""
        if not self.has_data:
            return ["empty"]
        wanted = [
            ("intro", True),
            ("books", True),
            ("pages", self.club_pages_read > 0),
            ("favorite", self.favorite_book is not None),
            ("least_favorite", self.least_favorite_book is not None),
            ("divisive", self.most_divisive_book is not None),
            ("hot_take", self.hot_take is not None),
            ("critics", bool(self.critics)),
            ("rivalry", self.rivalry is not None),
            ("persona", self.persona is not None),
            ("you", self.you is not None),
            ("suggesters", self.best_suggester is not None),
            ("kingmaker", self.kingmaker is not None),
            ("club_life", self.club_life),
            ("club_personality", self.club_personality is not None),
            ("outro", True),
        ]
        return [name for name, show in wanted if show]


CRITIC_TOUGH = "Tough Critic"
CRITIC_FAN = "Hype Goblin"
CRITIC_STEADY = "Right on the Pulse"


def critic_title(offset: float, rating_max: int) -> str:
    """Name a member's rating style from how far they sit from the group."""
    threshold = rating_max * CRITIC_THRESHOLD_SHARE
    if offset <= -threshold:
        return CRITIC_TOUGH
    if offset >= threshold:
        return CRITIC_FAN
    return CRITIC_STEADY


def _display_name(user: User) -> str:
    """A member's first name, or their username when they haven't set one."""
    return (user.first_name or "").strip() or user.username


def _display_names(users: list[User]) -> dict:
    """Map each user's id to a friendly name, using full names where first names clash."""
    unique = {u.pk: u for u in users}.values()
    firsts = Counter((u.first_name or "").strip().lower() for u in unique if (u.first_name or "").strip())
    names: dict = {}
    for user in unique:
        first = (user.first_name or "").strip()
        if first and firsts[first.lower()] == 1:
            names[user.pk] = first
        else:
            names[user.pk] = user.get_full_name().strip() or user.username
    return names


def club_time_zone(book_club: BookClub) -> ZoneInfo:
    """The time zone a club's year runs in: the one its latest meeting was scheduled in.

    Falls back to the site's time zone when the club has no meetings or the zone is unknown.
    Every member sees the same recap this way, whatever their own browser's time zone.
    """
    from core.models import Meeting  # noqa: PLC0415

    name = (
        Meeting.objects.filter(book_club=book_club)
        .exclude(timezone="")
        .order_by("-meeting_at")
        .values_list("timezone", flat=True)
        .first()
    )
    if name:
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError, ValueError:
            pass
    return ZoneInfo(settings.TIME_ZONE)


def year_window(book_club: BookClub, year: int) -> tuple[datetime, datetime]:
    """The start (inclusive) and end (exclusive) of ``year`` in the club's time zone."""
    zone = club_time_zone(book_club)
    return datetime(year, 1, 1, tzinfo=zone), datetime(year + 1, 1, 1, tzinfo=zone)


def _dot_percent(value: float, rating_max: int) -> float:
    """Where a rating sits along the track, kept clear of the ends."""
    percent = round(value / rating_max * 100, 2) if rating_max else 0
    return min(max(percent, DOT_MIN_PERCENT), DOT_MAX_PERCENT)


def _group_columns(points: list[tuple[WrappedRating, float]], gap: float) -> list[list[tuple[WrappedRating, float]]]:
    """Group sorted (rating, percent) points so column centers sit at least ``gap`` apart."""
    groups: list[list[tuple[WrappedRating, float]]] = []
    for point in points:
        if groups and point[1] - groups[-1][0][1] < gap:
            groups[-1].append(point)
        else:
            groups.append([point])

    def center(group: list[tuple[WrappedRating, float]]) -> float:
        return statistics.fmean(p for _, p in group)

    # Averaging can pull two neighbours back within a dot of each other; merge those.
    while len(groups) > 1:
        gaps = [center(groups[i + 1]) - center(groups[i]) for i in range(len(groups) - 1)]
        closest = min(range(len(gaps)), key=gaps.__getitem__)
        if gaps[closest] >= gap:
            break
        groups[closest : closest + 2] = [groups[closest] + groups[closest + 1]]
    return groups


def _initial_labels(names: dict) -> dict:
    """Short labels for dots: one initial, or two letters where initials clash.

    ``names`` maps a key to (display name, last name). Clashing members get the first
    two letters of their first name ("Jo"), then first and last initials ("JS").
    """

    def first_word(name: str) -> str:
        return (name.split() or ["?"])[0]

    def two_letters(name: str) -> str:
        return first_word(name)[:2].capitalize()

    def first_last(name: str, last_name: str) -> str:
        words = name.split()
        last = (last_name or "").strip() or (words[-1] if len(words) > 1 else "")
        return (first_word(name)[:1] + last[:1]).upper() if last else two_letters(name)

    labels = {key: first_word(name)[:1].upper() for key, (name, _) in names.items()}
    for make in (lambda n, _l: two_letters(n), first_last):
        counts = Counter(labels.values())
        clashing = [key for key, label in labels.items() if counts[label] > 1]
        if not clashing:
            break
        for key in clashing:
            labels[key] = make(*names[key])
    return labels


def build_scale(
    ratings: list[WrappedRating], rating_max: int, viewer: User | None, name_for: Callable[[User], str]
) -> WrappedScale:
    """Lay out ratings as columns along a 0..rating_max track, the viewer on top of theirs."""
    small = len(ratings) > MAX_FULL_SIZE_DOTS
    gap = SMALL_DOT_COLUMN_GAP if small else DOT_COLUMN_GAP
    viewer_pk = viewer.pk if viewer is not None else None
    others = {r.user.pk: (name_for(r.user), r.user.last_name) for r in ratings if r.user.pk != viewer_pk}
    labels = _initial_labels(others)

    points = sorted(
        ((r, _dot_percent(r.value, rating_max)) for r in ratings),
        key=lambda p: (p[1], p[0].value, name_for(p[0].user).lower()),
    )
    columns = []
    for group in _group_columns(points, gap):
        dots = [
            WrappedDot(
                user=r.user,
                value=r.value,
                name="You" if r.user.pk == viewer_pk else name_for(r.user),
                label="You" if r.user.pk == viewer_pk else labels[r.user.pk],
                is_you=r.user.pk == viewer_pk,
            )
            for r, _ in group
        ]
        dots.sort(key=lambda d: d.is_you)
        percent = round(statistics.fmean(p for _, p in group))
        columns.append(WrappedDotColumn(percent=percent, dots=dots))
    return WrappedScale(columns=columns, small=small)


def _finished_entries(book_club: BookClub, window: tuple[datetime, datetime]) -> list[BookClubCurrentBookHistory]:
    """Return one history entry per book the club finished in the year ``window``, oldest first.

    A book read twice in the same year keeps its latest finish.
    """
    start, end = window
    entries = (
        book_club.current_book_history.filter(closed_at__isnull=False, closed_at__gte=start, closed_at__lt=end)
        .select_related("book", "suggested_by_user", "set_from_poll")
        .order_by("-closed_at")
    )
    seen: set = set()
    unique: list[BookClubCurrentBookHistory] = []
    for entry in entries:
        if entry.book_id in seen:
            continue
        seen.add(entry.book_id)
        unique.append(entry)
    unique.reverse()
    return unique


def _suggesters_by_book(entries: list[BookClubCurrentBookHistory]) -> dict:
    """Map each finished book's id to the member who suggested it, when known."""
    from core.models import BookClubPollOption, User  # noqa: PLC0415

    suggested: dict = {}
    poll_pairs = [(e.set_from_poll_id, e.book_id) for e in entries if e.set_from_poll_id]
    if poll_pairs:
        options = BookClubPollOption.objects.filter(
            poll_id__in=[p for p, _ in poll_pairs],
            book_id__in=[b for _, b in poll_pairs],
            added_by_user__isnull=False,
        ).values_list("poll_id", "book_id", "added_by_user_id")
        wanted = set(poll_pairs)
        user_ids = {u for p, b, u in options if (p, b) in wanted}
        users = User.objects.in_bulk(user_ids)
        for poll_id, book_id, user_id in options:
            if (poll_id, book_id) in wanted and user_id in users:
                suggested.setdefault(book_id, users[user_id])
    for entry in entries:
        if entry.book_id not in suggested and entry.suggested_by_user is not None:
            suggested[entry.book_id] = entry.suggested_by_user
    return suggested


def _pages_for(rating: BookClubRating, page_count: int | None) -> int:
    """Pages one member read of one book: all of it once rated, else their progress share."""
    if not page_count:
        return 0
    if rating.rating is not None:
        return page_count
    if rating.reading_progress:
        return round(page_count * rating.reading_progress / 100)
    return 0


def _build_readers(rows: list[BookClubRating], books_by_id: dict, members: dict) -> list[WrappedReader]:
    """Total books and pages per member, most pages first."""
    books_read: Counter = Counter()
    pages_read: Counter = Counter()
    for row in rows:
        if row.rated_by_user_id not in members:
            continue
        page_count = books_by_id[row.book_id].book.page_count
        pages_read[row.rated_by_user_id] += _pages_for(row, page_count)
        if row.rating is not None:
            books_read[row.rated_by_user_id] += 1
    readers = [
        WrappedReader(user=members[uid], books_read=books_read[uid], pages_read=pages_read[uid])
        for uid in set(books_read) | set(pages_read)
        if books_read[uid] or pages_read[uid]
    ]
    readers.sort(key=lambda r: (-r.pages_read, -r.books_read, r.user.username.lower()))
    return readers


def _build_critics(books: list[WrappedBook], rating_max: int, viewer: User | None) -> list[WrappedCritic]:
    """Each member's average gap from everyone else's rating, harshest first."""
    gaps: dict = defaultdict(list)
    users: dict = {}
    for wrapped_book in books:
        if len(wrapped_book.ratings) < MIN_SHARED_BOOKS:
            continue
        total = sum(r.value for r in wrapped_book.ratings)
        others_count = len(wrapped_book.ratings) - 1
        for rating in wrapped_book.ratings:
            others_mean = (total - rating.value) / others_count
            gaps[rating.user.pk].append(rating.value - others_mean)
            users[rating.user.pk] = rating.user
    critics = []
    for user_id, user_gaps in gaps.items():
        if len(user_gaps) < MIN_CRITIC_BOOKS:
            continue
        offset = statistics.fmean(user_gaps)
        critics.append(
            WrappedCritic(
                user=users[user_id],
                offset=offset,
                books_compared=len(user_gaps),
                title=critic_title(offset, rating_max),
                is_viewer=viewer is not None and user_id == viewer.pk,
            )
        )
    critics.sort(key=lambda c: (c.offset, c.user.username.lower()))
    return _with_bars(critics)


def _with_bars(critics: list[WrappedCritic]) -> list[WrappedCritic]:
    """Size each critic's bar against the widest offset in the list."""
    widest = max((abs(c.offset) for c in critics), default=0)
    if widest:
        critics = [replace(c, bar_percent=round(abs(c.offset) / widest * 100)) for c in critics]
    return critics


def _build_suggesters(books: list[WrappedBook]) -> list[WrappedSuggester]:
    """Members whose picks the club read, most picks first."""
    picks: dict = defaultdict(list)
    users: dict = {}
    for wrapped_book in books:
        if wrapped_book.suggested_by is None:
            continue
        picks[wrapped_book.suggested_by.pk].append(wrapped_book)
        users[wrapped_book.suggested_by.pk] = wrapped_book.suggested_by
    suggesters = []
    for user_id, user_books in picks.items():
        values = [r.value for b in user_books for r in b.ratings]
        suggesters.append(
            WrappedSuggester(
                user=users[user_id],
                books=len(user_books),
                average=statistics.fmean(values) if values else None,
            )
        )
    suggesters.sort(key=lambda s: (-s.books, s.user.username.lower()))
    return suggesters


def _matches(books: list[WrappedBook], viewer: User, is_current: Callable[[User], bool]) -> list[WrappedMatch]:
    """How far the viewer's ratings sit from each other current member's, closest first."""
    diffs: dict = defaultdict(list)
    users: dict = {}
    for wrapped_book in books:
        mine = next((r.value for r in wrapped_book.ratings if r.user.pk == viewer.pk), None)
        if mine is None:
            continue
        for rating in wrapped_book.ratings:
            if rating.user.pk == viewer.pk or not is_current(rating.user):
                continue
            diffs[rating.user.pk].append(abs(mine - rating.value))
            users[rating.user.pk] = rating.user
    matches = [
        WrappedMatch(user=users[uid], average_difference=statistics.fmean(d), shared_books=len(d))
        for uid, d in diffs.items()
        if len(d) >= MIN_SHARED_BOOKS
    ]
    matches.sort(key=lambda m: (m.average_difference, -m.shared_books, m.user.username.lower()))
    return matches


def _build_you(wrapped: ClubWrapped, critics: list[WrappedCritic], first_to_rate: Counter) -> WrappedYou | None:
    """The viewer's own slide, or None when they didn't read anything that year.

    ``critics`` includes members who left, so the viewer always gets their own title.
    Taste twin and least alike only ever name members who are still in the club.
    """
    viewer, books, readers = wrapped.viewer, wrapped.books, wrapped.readers
    if viewer is None:
        return None
    reader = next((r for r in readers if r.user.pk == viewer.pk), None)
    if reader is None:
        return None
    my_ratings = [
        (wrapped_book, rating.value)
        for wrapped_book in books
        for rating in wrapped_book.ratings
        if rating.user.pk == viewer.pk
    ]
    favorite, favorite_rating = (None, None)
    if my_ratings:
        # Highest rating wins; on a tie, the club's higher average breaks it.
        favorite, favorite_rating = max(my_ratings, key=lambda pair: (pair[1], pair[0].average or 0))
    matches = _matches(books, viewer, wrapped.is_current_member)
    opposite = matches[-1] if len(matches) >= MIN_SHARED_BOOKS else None
    return WrappedYou(
        books_read=reader.books_read,
        pages_read=reader.pages_read,
        average=statistics.fmean(v for _, v in my_ratings) if my_ratings else None,
        favorite=favorite,
        favorite_rating=favorite_rating,
        critic=next((c for c in critics if c.is_viewer), None),
        taste_twin=matches[0] if matches else None,
        opposite=opposite,
        first_to_rate=first_to_rate.get(viewer.pk, 0),
    )


def build_club_wrapped(book_club: BookClub, year: int, viewer: User | None = None) -> ClubWrapped:
    """Compute a club's year in review.

    Args:
        book_club: The club.
        year: Calendar year, in the club's time zone (see ``club_time_zone``).
        viewer: The member looking at it, for the "your year" slide and highlights.

    Returns:
        The recap. ``has_data`` is False when the club finished nothing that year.
    """
    from core.models import (  # noqa: PLC0415
        BookClubConfiguration,
        BookClubRating,
        Meeting,
        User,
        UserSticker,
    )

    config = book_club.get_configuration()
    scale = config.rating_scale_type if config else BookClubConfiguration.RatingScaleType.FIVE_STAR
    rating_max = 5 if scale == BookClubConfiguration.RatingScaleType.FIVE_STAR else 10

    wrapped = ClubWrapped(
        book_club=book_club,
        year=year,
        rating_max=rating_max,
        member_count=book_club.memberships.count(),
        viewer=viewer,
    )

    window = year_window(book_club, year)
    entries = _finished_entries(book_club, window)
    if not entries:
        return wrapped

    suggested = _suggesters_by_book(entries)
    rows = list(
        BookClubRating.objects.filter(book_club=book_club, book_id__in=[e.book_id for e in entries])
        .select_related("rated_by_user")
        .order_by("created_at")
    )
    ratings_by_book: dict = defaultdict(list)
    for row in rows:
        normalized = row.normalize_rating(scale)
        if normalized is not None:
            ratings_by_book[row.book_id].append(WrappedRating(user=row.rated_by_user, value=normalized))

    wrapped.books = [
        WrappedBook(
            book=entry.book,
            finished_at=entry.closed_at,
            started_at=entry.set_at,
            suggested_by=suggested.get(entry.book_id),
            ratings=ratings_by_book.get(entry.book_id, []),
            rating_max=rating_max,
        )
        for entry in entries
        if entry.closed_at is not None
    ]
    books_by_id = {b.book.pk: b for b in wrapped.books}

    # Anyone who rated counts, including people who have since left the club: their
    # ratings stay in every average and offset, but awards and lists only name members
    # who are still in the club (see ClubWrapped.is_current_member).
    current_members = list(User.objects.filter(memberships__book_club=book_club))
    wrapped.member_ids = {u.pk for u in current_members}
    members = {row.rated_by_user_id: row.rated_by_user for row in rows}
    wrapped.readers = _build_readers(rows, books_by_id, members)
    all_critics = _build_critics(wrapped.books, rating_max, viewer)
    wrapped.critics = _with_bars([c for c in all_critics if wrapped.is_current_member(c.user)])
    wrapped.suggesters = [s for s in _build_suggesters(wrapped.books) if wrapped.is_current_member(s.user)]

    start, end = window
    wrapped.meetings_held = Meeting.objects.filter(
        book_club=book_club, meeting_at__gte=start, meeting_at__lt=end, meeting_at__lte=timezone.now()
    ).count()
    # Stickers for a book count when the book is in this recap, so "first to rate" never
    # outnumbers the books. Stickers with no book (streaks) count by when they were earned.
    stickers = UserSticker.objects.filter(book_club=book_club).filter(
        Q(book_id__in=list(books_by_id)) | Q(book__isnull=True, awarded_at__gte=start, awarded_at__lt=end)
    )
    wrapped.stickers_earned = stickers.count()
    first_to_rate = Counter(stickers.filter(sticker=FIRST_RATING).values_list("user_id", flat=True))
    # The fastest rater award only goes to members who are still in the club.
    named_first = {
        uid: count for uid, count in first_to_rate.items() if not wrapped.member_ids or uid in wrapped.member_ids
    }
    if named_first:
        wrapped.first_to_rate_most = max(named_first.values())
        leader_ids = [uid for uid, count in named_first.items() if count == wrapped.first_to_rate_most]
        wrapped.first_to_rate_leaders = list(User.objects.filter(pk__in=leader_ids))

    wrapped.you = _build_you(wrapped, all_critics, first_to_rate)

    # Names: current members plus anyone who rated or suggested, so a shared first name is spotted.
    people = [*current_members, *members.values()]
    people += [b.suggested_by for b in wrapped.books if b.suggested_by is not None]
    people += wrapped.first_to_rate_leaders
    if viewer is not None:
        people.append(viewer)
    wrapped.names = _display_names(people)
    return wrapped
