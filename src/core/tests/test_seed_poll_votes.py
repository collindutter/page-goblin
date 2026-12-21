"""Seed data only puts votes on polls that are open for voting or closed."""

import io

import pytest
from django.core.management import call_command

from core.models import BookClubPoll


@pytest.mark.django_db
def test_seed_puts_no_votes_on_polls_still_taking_suggestions():
    """In the real app nobody can vote before voting opens, so seeded data shouldn't either."""
    call_command("seed_data", "--no-superuser", stdout=io.StringIO())

    polls = list(BookClubPoll.objects.prefetch_related("votes"))
    taking_suggestions_with_votes = [poll for poll in polls if poll.is_accepting_suggestions() and poll.votes.all()]
    not_open_with_votes = [
        poll
        for poll in polls
        if poll.status not in (BookClubPoll.Status.ACTIVE, BookClubPoll.Status.CLOSED) and poll.votes.all()
    ]

    assert any(poll.votes.all() for poll in polls)
    assert taking_suggestions_with_votes == []
    assert not_open_with_votes == []
