"""Wrapped's "hot take of the year": the one rating that stood furthest from everyone else's.

The rule, so every member sees the same slide:

* Only books with at least ``MIN_RATINGS`` ratings count, so "everyone else" is more than one person.
* For each rating by a current member, the gap is how far it sits from the mean of everyone
  else's ratings of that book. Members who left still count in that mean, but are never the take.
* The gap must be at least ``HOT_TAKE_GAP_SHARE`` of the scale (1.5 stars, or 3 points on a
  10-point scale), and the take must stand alone: the book's highest (or lowest) rating, with
  nobody else within ``LONE_GAP_SHARE`` of the scale (1 star, or 2 points). Two people who
  both loved a book everyone else panned are a split, which the divisive slide already shows.
* The most divisive book is left out, since the slide before already shows every rating of it.
  When the only hot take is on that book, there's no slide.
* The biggest gap wins; then the book with more ratings; then the member's name, then the title.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import User
    from core.services.wrapped import ClubWrapped, WrappedBook, WrappedRating

# A book needs this many ratings: the take plus at least two others.
MIN_RATINGS = 3
# How far (as a share of the scale) a rating must sit from everyone else's mean.
HOT_TAKE_GAP_SHARE = 0.3
# Nobody else may have rated within this share of the scale of the take.
LONE_GAP_SHARE = 0.2
# Gaps closer than this are equal (they come from float division).
SAME_GAP = 1e-9
# Decimal places gaps are rounded to before comparing for ties.
GAP_DIGITS = 6


@dataclass(frozen=True)
class WrappedHotTake:
    """One member's rating that stood alone, and how everyone else rated the same book."""

    book: WrappedBook
    user: User
    value: float
    others_average: float
    others_count: int
    is_viewer: bool

    @property
    def gap(self) -> float:
        """How far the take sits from everyone else's mean."""
        return abs(self.value - self.others_average)

    @property
    def is_high(self) -> bool:
        """True when the member liked the book far more than everyone else (else far less)."""
        return self.value > self.others_average

    @property
    def is_own_pick(self) -> bool:
        """True when the member suggested the book they rated so differently."""
        suggested_by = self.book.suggested_by
        return suggested_by is not None and suggested_by.pk == self.user.pk


def _stands_alone(take: WrappedRating, others: list[WrappedRating], high: bool, lone_gap: float) -> bool:  # noqa: FBT001
    """True when every other rating sits at least ``lone_gap`` below (or above) the take."""
    if high:
        return all(take.value - other.value >= lone_gap for other in others)
    return all(other.value - take.value >= lone_gap for other in others)


def _takes(wrapped: ClubWrapped, book: WrappedBook) -> list[WrappedHotTake]:
    """Every rating of ``book`` that qualifies as a hot take."""
    if len(book.ratings) < MIN_RATINGS:
        return []
    needed_gap = wrapped.rating_max * HOT_TAKE_GAP_SHARE - SAME_GAP
    lone_gap = wrapped.rating_max * LONE_GAP_SHARE - SAME_GAP
    viewer_pk = wrapped.viewer.pk if wrapped.viewer is not None else None
    takes = []
    for rating in book.ratings:
        if not wrapped.is_current_member(rating.user):
            continue
        others = [r for r in book.ratings if r is not rating]
        others_average = sum(r.value for r in others) / len(others)
        if abs(rating.value - others_average) < needed_gap:
            continue
        if not _stands_alone(rating, others, rating.value > others_average, lone_gap):
            continue
        takes.append(
            WrappedHotTake(
                book=book,
                user=rating.user,
                value=rating.value,
                others_average=others_average,
                others_count=len(others),
                is_viewer=rating.user.pk == viewer_pk,
            )
        )
    return takes


def find_hot_take(wrapped: ClubWrapped) -> WrappedHotTake | None:
    """The club's hot take of the year, or None when no rating stood far enough apart."""
    divisive = wrapped.most_divisive_book
    takes = [take for book in wrapped.books if book is not divisive for take in _takes(wrapped, book)]
    if not takes:
        return None
    return min(
        takes,
        key=lambda t: (
            -round(t.gap, GAP_DIGITS),
            -len(t.book.ratings),
            wrapped.name_for(t.user).lower(),
            t.book.book.title.lower(),
        ),
    )
