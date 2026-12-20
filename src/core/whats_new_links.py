"""Where each What's new highlight's "Try it" button takes a member.

Highlights name a target with ``{try: key}`` in the notes file. Each key here turns into a URL for
the member looking at the page, or None when there's nothing to take them to (no club, no
upcoming meeting...), in which case the button is left out.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.urls import reverse
from django.utils import timezone

from core.models import BookClubMembership, BookClubPoll, Meeting

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.models import BookClub, User


def _clubs(user: User) -> list[BookClub]:
    memberships = BookClubMembership.objects.filter(user=user).select_related("book_club").ordered_for_display()
    return [membership.book_club for membership in memberships]


def _current_book_page(user: User, anchor: str) -> str | None:
    for club in _clubs(user):
        if club.current_book_id:
            return reverse("book_detail", args=[club.id, club.current_book_id]) + anchor
    return None


def _rating_scale(_user: User) -> str | None:
    return reverse("account_rating_scale")


def _recommend(user: User) -> str | None:
    return _current_book_page(user, "#recommendations")


def _notes(user: User) -> str | None:
    return _current_book_page(user, "#my-notes")


def _rsvp(user: User) -> str | None:
    meeting = Meeting.objects.filter(book_club__in=_clubs(user)).upcoming().first()
    return reverse("meeting_detail", args=[meeting.book_club_id, meeting.id]) if meeting else None


def _promise_vote(user: User) -> str | None:
    # Voting is open by the clock even before the scheduled job flips a poll's status to active.
    now = timezone.now()
    poll = (
        BookClubPoll.objects.filter(
            book_club__in=_clubs(user),
            status__in=[BookClubPoll.Status.DRAFT, BookClubPoll.Status.ACTIVE],
            poll_opens_at__lte=now,
            poll_closes_at__gt=now,
        )
        .order_by("poll_closes_at")
        .first()
    )
    return reverse("poll_detail", args=[poll.book_club_id, poll.id]) if poll else None


def _stickers(user: User) -> str | None:
    return reverse("public_profile", args=[user.username]) + "#stickers-heading"


TRY_IT_TARGETS: dict[str, Callable[[User], str | None]] = {
    "rating-scale": _rating_scale,
    "recommend": _recommend,
    "rsvp": _rsvp,
    "promise-vote": _promise_vote,
    "notes": _notes,
    "stickers": _stickers,
}


def try_it_url(key: str, user: User) -> str | None:
    """Return the page a highlight's Try it button opens for this member, or None to hide it."""
    target = TRY_IT_TARGETS.get(key)
    return target(user) if target else None
