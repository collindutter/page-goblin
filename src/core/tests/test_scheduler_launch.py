"""Existing backend scheduler wiring and restart catch-up, without starting services."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from apscheduler.triggers.interval import IntervalTrigger
from django.utils import timezone

from core.models import BookClubPoll, MeetingProposal
from core.notifications import NotificationType
from core.notifications.models import SentReminderRecord
from core.tasks.polls import process_polls_task
from core.tasks.proposals import process_proposals_task
from core.tasks.reminders import process_reminders_task
from demo.management.commands.run_scheduler import Command

pytestmark = pytest.mark.django_db


def test_scheduler_restart_jobs_scan_immediately_and_coalesce():
    """Restart replaces named minute scans and runs them immediately, even if startup is delayed."""
    before = timezone.now()
    first = Command().create_scheduler()
    restarted = Command().create_scheduler()
    after = timezone.now()
    assert len(restarted.get_jobs()) == 6
    assert {job.id for job in first.get_jobs()} == {job.id for job in restarted.get_jobs()}
    for name in ("process_polls", "process_proposals", "process_reminders"):
        job = restarted.get_job(name)
        assert job is not None
        assert before <= job.next_run_time <= after
        assert isinstance(job.trigger, IntervalTrigger)
        assert job.trigger.interval == timedelta(minutes=1)
        assert job.coalesce is True
        assert job.max_instances == 1
        assert job.misfire_grace_time is None


@pytest.mark.parametrize("job_id", ["process_polls", "process_proposals", "process_reminders"])
def test_scheduler_enqueued_task_catches_up_real_domain_after_restart(
    job_id, poll, poll_option, meeting_proposal, monkeypatch, django_capture_on_commit_callbacks
):
    """Real scheduled wrappers enqueue real actors; repeated scans persist catch-up exactly once."""
    now = timezone.now()
    BookClubPoll.objects.filter(pk=poll.pk).update(
        status="active" if job_id == "process_reminders" else "draft",
        poll_opens_at=now - timedelta(days=2),
        poll_closes_at=now + timedelta(minutes=30) if job_id == "process_reminders" else now - timedelta(days=1),
    )
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(status="draft", closes_at=now - timedelta(days=1))
    club_delivery = Mock()
    user_delivery = Mock()
    monkeypatch.setattr("core.models.notify_book_club", club_delivery)
    monkeypatch.setattr("core.models.notify_user", user_delivery)
    actor = {
        "process_polls": process_polls_task,
        "process_proposals": process_proposals_task,
        "process_reminders": process_reminders_task,
    }[job_id]
    enqueue = Mock(side_effect=lambda message, **_kwargs: message)
    monkeypatch.setattr(actor.broker, "enqueue", enqueue)
    for _ in range(2):
        job = Command().create_scheduler().get_job(job_id)
        assert job is not None
        job.func()
        message = enqueue.call_args.args[0]
        assert message.actor_name == actor.actor_name
        with django_capture_on_commit_callbacks(execute=True):
            actor(*message.args, **message.kwargs)
    assert enqueue.call_count == 2
    poll.refresh_from_db()
    meeting_proposal.refresh_from_db()
    if job_id == "process_polls":
        assert poll.status == "closed"
        club_delivery.assert_called_once()
        assert club_delivery.call_args.args[1] == NotificationType.POLL_RESULTS_AVAILABLE
        assert not SentReminderRecord.objects.filter(notification_type="poll_opened").exists()
    elif job_id == "process_proposals":
        assert meeting_proposal.status == "closed"
        club_delivery.assert_called_once()
        assert club_delivery.call_args.args[1] == NotificationType.MEETING_PROPOSAL_CLOSED
    else:
        assert poll.status == "active"
        user_delivery.assert_called_once()
        assert user_delivery.call_args.args[1] == NotificationType.POLL_CLOSING_SOON
        club_delivery.assert_not_called()
    assert SentReminderRecord.objects.count() == 1
