"""Closing a poll early records when it really closed."""

from datetime import timedelta

import pytest
from django.utils import timezone

from core.models import BookClubPoll, BookClubPollOption, BookClubPollVote


@pytest.mark.django_db
def test_close_early_moves_closing_time_to_now(active_poll, book, user):
    """Closing early sets the closing time to now instead of keeping the planned one."""
    BookClubPoll.objects.filter(pk=active_poll.pk).update(status=BookClubPoll.Status.ACTIVE)
    active_poll.refresh_from_db()
    option = BookClubPollOption.objects.create(poll=active_poll, book=book, option_index=1, added_by_user=user)
    BookClubPollVote.objects.create_vote(active_poll, user, {option.id: 1})
    planned = active_poll.poll_closes_at
    before = timezone.now()

    active_poll.close_poll_early(closed_by_user=user)

    active_poll.refresh_from_db()
    assert active_poll.status == BookClubPoll.Status.CLOSED
    assert before <= active_poll.poll_closes_at <= timezone.now()
    assert active_poll.poll_closes_at < planned


@pytest.mark.django_db
def test_close_early_keeps_an_earlier_closing_time(active_poll, book, user):
    """A poll already past its planned close keeps that time rather than moving later."""
    BookClubPoll.objects.filter(pk=active_poll.pk).update(status=BookClubPoll.Status.ACTIVE)
    active_poll.refresh_from_db()
    option = BookClubPollOption.objects.create(poll=active_poll, book=book, option_index=1, added_by_user=user)
    BookClubPollVote.objects.create_vote(active_poll, user, {option.id: 1})
    past = timezone.now() - timedelta(minutes=5)
    BookClubPoll.objects.filter(pk=active_poll.pk).update(poll_closes_at=past)
    active_poll.refresh_from_db()

    active_poll.close_poll_early(closed_by_user=user)

    active_poll.refresh_from_db()
    assert active_poll.poll_closes_at == past
