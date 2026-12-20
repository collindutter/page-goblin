"""Tests for the "Next meeting" line with your RSVP on the home page's club cards (issue #569)."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Meeting, MeetingRSVP

pytestmark = pytest.mark.django_db


def _meeting_url(meeting) -> str:
    return reverse("meeting_detail", kwargs={"book_club_id": meeting.book_club_id, "meeting_id": meeting.id})


def _home(client, user) -> str:
    client.force_login(user)
    return client.get(reverse("index")).content.decode()


def _next_meeting_line(content: str) -> str:
    start = content.rindex("<a ", 0, content.index('data-testid="club-next-meeting"'))
    return " ".join(content[start : content.index("</a>", start)].split())


@pytest.mark.parametrize(
    ("response", "text"),
    [
        ("going", "You're going"),
        ("maybe", "You might go"),
        ("not_going", "You can't go"),
    ],
)
def test_card_shows_your_answer(client, user, upcoming_meeting, response, text):
    """The club card shows the next meeting's date and the member's own answer."""
    MeetingRSVP.objects.set_response(upcoming_meeting, user, response)
    line = _next_meeting_line(_home(client, user))
    assert "Next meeting:" in line
    assert text in line
    assert _meeting_url(upcoming_meeting) in line


def test_card_asks_when_you_have_not_answered(client, user, other_user, other_membership, upcoming_meeting):
    """With no answer of your own, the line asks, even if someone else has answered."""
    MeetingRSVP.objects.set_response(upcoming_meeting, other_user, "going")
    line = _next_meeting_line(_home(client, user))
    assert "Are you going?" in line
    assert "You're going" not in line


def test_no_line_without_an_upcoming_meeting(client, user, meeting):
    """A club whose only meeting already happened shows no Next meeting line."""
    assert 'data-testid="club-next-meeting"' not in _home(client, user)


def test_line_uses_the_soonest_upcoming_meeting(client, user, book_club, book, upcoming_meeting):
    """When a club has several upcoming meetings, the card shows the soonest."""
    later = Meeting.objects.create(
        book_club=book_club, book=book, in_charge_user=user, meeting_at=timezone.now() + timedelta(days=30)
    )
    MeetingRSVP.objects.set_response(later, user, "going")
    line = _next_meeting_line(_home(client, user))
    assert _meeting_url(upcoming_meeting) in line
    assert "Are you going?" in line


def test_next_by_club_only_attaches_the_users_own_answer(
    user, other_user, other_membership, book_club, upcoming_meeting
):
    """next_by_club attaches only the given user's RSVP and skips clubs without meetings."""
    MeetingRSVP.objects.set_response(upcoming_meeting, other_user, "not_going")
    MeetingRSVP.objects.set_response(upcoming_meeting, user, "maybe")
    found = Meeting.objects.next_by_club([book_club.id], other_user)
    assert found[book_club.id] == upcoming_meeting
    assert found[book_club.id].my_rsvp.response == "not_going"
    assert Meeting.objects.next_by_club([], user) == {}
