"""Wrapped's "rivalry of the year" slide: the two members whose ratings sat furthest apart.

Every pair of current members is compared on the books they both rated, with the same
math as the "taste twin" and "least alike" lines on the viewer's slide (``_matches`` in
``wrapped.py``): the average absolute difference between their ratings, on the club's
scale. The pair with the biggest average gap is the rivalry, when it's a real one.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import User
    from core.services.wrapped import ClubWrapped, WrappedBook

# Two members need this many books they both rated to be rivals: one or two books is a
# bad night, not a rivalry.
RIVALRY_MIN_SHARED_BOOKS = 3
# Each rival must have rated at least this share of the club's books that year, so the
# rivalry is between regulars and not two members who overlapped on a handful of books.
RIVALRY_MIN_READ_SHARE = 0.5
# The pair's average gap must be at least this share of the scale: 0.75 stars on a 5-star
# scale, 1.5 points on a 10-point scale. A quarter star already makes a "Tough Critic", and
# a single book needs 1.5 stars between its top and bottom ratings to be "divisive"; a
# pair that lands three quarters of a star apart on every book they share, on average,
# disagrees on most of them, which is a rivalry. Below this the slide stays hidden, so
# a club that mostly agrees isn't told it has rivals.
RIVALRY_GAP_SHARE = 0.15
# A book counts as common ground when the two ratings sit within this share of the
# scale: half a star on 5 stars, one point on 10.
AGREE_GAP_SHARE = 0.1
# Gaps closer than this are equal (they come from float division).
SAME_GAP = 1e-9


@dataclass(frozen=True)
class RivalryBook:
    """One book both rivals rated, with each one's rating (left rival first)."""

    book: WrappedBook
    left: float
    right: float

    @property
    def gap(self) -> float:
        """How far apart the two ratings were."""
        return abs(self.left - self.right)

    @property
    def same(self) -> bool:
        """True when both gave the very same rating."""
        return self.gap < SAME_GAP


@dataclass(frozen=True)
class WrappedRivalry:
    """The rivalry of the year: two members, how far apart they rated, and the books that show it.

    ``left`` is the viewer when they're one of the two, else the rival whose name sorts first.
    """

    left: User
    right: User
    average_gap: float
    shared_books: int
    clash: RivalryBook
    common_ground: RivalryBook | None
    agreed_count: int
    rating_max: int
    left_is_viewer: bool = False
    right_is_viewer: bool = False

    @property
    def has_viewer(self) -> bool:
        """True when the viewer is one of the rivals."""
        return self.left_is_viewer or self.right_is_viewer

    @property
    def agreed_phrase(self) -> str:
        """How often they found common ground: "once", "twice" or "3 times"."""
        return {1: "once", 2: "twice"}.get(self.agreed_count, f"{self.agreed_count} times")

    @property
    def unit(self) -> str:
        """What the club's ratings are counted in: "stars" or "points"."""
        return "stars" if self.rating_max == 5 else "points"  # noqa: PLR2004


def _pair_books(books: list[WrappedBook], current: dict) -> dict:
    """Every pair of current members mapped to the books they both rated, with both ratings.

    Keys are (lower pk, higher pk); values are lists of (book, lower pk's rating, higher pk's rating).
    """
    pairs: dict = defaultdict(list)
    for wrapped_book in books:
        by_user = {r.user.pk: r.value for r in wrapped_book.ratings if r.user.pk in current}
        for first, second in combinations(sorted(by_user), 2):
            pairs[first, second].append((wrapped_book, by_user[first], by_user[second]))
    return pairs


def build_rivalry(wrapped: ClubWrapped) -> WrappedRivalry | None:
    """The club's rivalry of the year, or None when no pair of current members qualifies.

    Rules: both members still belong to the club (members who left are never named); each
    rated at least ``RIVALRY_MIN_READ_SHARE`` of the year's books; they rated at least
    ``RIVALRY_MIN_SHARED_BOOKS`` of the year's books in common; their average
    gap is at least ``RIVALRY_GAP_SHARE`` of the scale. The biggest average gap wins; a tie
    goes to the pair with more shared books, then to the pair whose names come first.
    """
    current: dict = {}
    rated: dict = defaultdict(int)
    for wrapped_book in wrapped.books:
        for rating in wrapped_book.ratings:
            if wrapped.is_current_member(rating.user):
                current[rating.user.pk] = rating.user
                rated[rating.user.pk] += 1
    # Only regulars: members who rated at least half the year's books.
    needed = len(wrapped.books) * RIVALRY_MIN_READ_SHARE
    current = {pk: user for pk, user in current.items() if rated[pk] >= needed}

    threshold = wrapped.rating_max * RIVALRY_GAP_SHARE - SAME_GAP
    candidates = []
    for (first_pk, second_pk), shared in _pair_books(wrapped.books, current).items():
        if len(shared) < RIVALRY_MIN_SHARED_BOOKS:
            continue
        gap = statistics.fmean(abs(a - b) for _, a, b in shared)
        if gap < threshold:
            continue
        names = sorted([wrapped.name_for(current[first_pk]).lower(), wrapped.name_for(current[second_pk]).lower()])
        candidates.append((gap, len(shared), names, first_pk, second_pk, shared))
    if not candidates:
        return None

    best_gap = max(c[0] for c in candidates)
    tied = [c for c in candidates if c[0] >= best_gap - SAME_GAP]
    gap, count, _, first_pk, second_pk, shared = min(tied, key=lambda c: (-c[1], c[2]))
    left, right = _order_rivals(wrapped, current[first_pk], current[second_pk])
    flip = left.pk != first_pk
    books = [RivalryBook(book=b, left=y if flip else x, right=x if flip else y) for b, x, y in shared]

    agree = wrapped.rating_max * AGREE_GAP_SHARE + SAME_GAP
    agreed = [b for b in books if b.gap <= agree]
    viewer_pk = wrapped.viewer.pk if wrapped.viewer is not None else None
    return WrappedRivalry(
        left=left,
        right=right,
        average_gap=gap,
        shared_books=count,
        # Ties: the first such book of the year (books come in the order the club finished them).
        clash=max(books, key=lambda b: round(b.gap, 6)),
        # The closest book they agreed on; among equal gaps, the one they both liked most.
        common_ground=min(agreed, key=lambda b: (round(b.gap, 6), -(b.left + b.right))) if agreed else None,
        agreed_count=len(agreed),
        rating_max=wrapped.rating_max,
        left_is_viewer=left.pk == viewer_pk,
        right_is_viewer=right.pk == viewer_pk,
    )


def _order_rivals(wrapped: ClubWrapped, first: User, second: User) -> tuple[User, User]:
    """Put the viewer on the left when they're one of the rivals, else whoever's name sorts first."""
    viewer_pk = wrapped.viewer.pk if wrapped.viewer is not None else None
    ordered = sorted([first, second], key=lambda u: (u.pk != viewer_pk, wrapped.name_for(u).lower(), u.pk))
    return ordered[0], ordered[1]
