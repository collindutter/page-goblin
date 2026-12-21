"""A closed meeting proposal shows one muted line that fits who is looking (issue #701)."""

import pytest
from django.urls import reverse

from core.models import MeetingProposal


@pytest.fixture
def closed_proposal(meeting_proposal):
    """The open proposal fixture, after responses closed."""
    meeting_proposal.status = MeetingProposal.Status.CLOSED
    meeting_proposal.save(update_fields=["status"])
    return meeting_proposal


def _note(client, book_club, proposal) -> str:
    url = reverse("meeting_proposal_detail", args=[book_club.id, proposal.id])
    content = client.get(url).content.decode()
    note = content[content.index('id="proposal-closed-note"') :]
    return note[: note.index("</div>")]


@pytest.mark.django_db
def test_admin_is_pointed_at_the_finalize_form(client, user, book_club, closed_proposal):
    """Admins schedule the meeting, so they are pointed at the form rather than told to wait."""
    client.force_login(user)

    note = _note(client, book_club, closed_proposal)

    assert "Pick the time below." in note
    assert "Waiting for" not in note
    assert "pg-alert" not in note


@pytest.mark.django_db
def test_member_is_told_an_admin_will_schedule(client, other_user, other_membership, book_club, closed_proposal):
    """Members are told an admin will schedule it, in a muted line rather than a box."""
    client.force_login(other_user)

    note = _note(client, book_club, closed_proposal)

    assert "Waiting for an admin to schedule the meeting." in note
    assert "Pick the time below." not in note
    assert "pg-alert" not in note
