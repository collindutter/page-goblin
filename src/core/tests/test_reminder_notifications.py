"""Tests for reminder notification processing."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.utils import timezone

from core.models import BookClubPoll, BookClubPollOption, BookClubPollVote
from core.notifications.models import SentReminderRecord


class TestSentReminderRecord:
    """Tests for the SentReminderRecord model."""

    @pytest.mark.django_db
    def test_has_been_sent_returns_false_when_not_sent(self, active_poll, other_user):
        """Check returns False when no record exists."""
        assert not SentReminderRecord.objects.has_been_sent(active_poll, "poll_closing_soon", other_user)

    @pytest.mark.django_db
    def test_record_sent_creates_record(self, active_poll, other_user):
        """Recording sent notification creates a record."""
        result = SentReminderRecord.objects.record_sent(active_poll, "poll_closing_soon", other_user)

        assert result is not None
        assert SentReminderRecord.objects.has_been_sent(active_poll, "poll_closing_soon", other_user)

    @pytest.mark.django_db
    def test_duplicate_record_sent_returns_none(self, active_poll, other_user):
        """Duplicate record_sent returns None (idempotent)."""
        first = SentReminderRecord.objects.record_sent(active_poll, "poll_closing_soon", other_user)
        second = SentReminderRecord.objects.record_sent(active_poll, "poll_closing_soon", other_user)

        assert first is not None
        assert second is None
        # Still only one record
        assert (
            SentReminderRecord.objects.filter(
                notification_type="poll_closing_soon",
                user=other_user,
            ).count()
            == 1
        )

    @pytest.mark.django_db
    def test_different_notification_types_tracked_separately(self, active_poll, other_user):
        """Different notification types are tracked independently."""
        SentReminderRecord.objects.record_sent(active_poll, "poll_closing_soon", other_user)

        assert SentReminderRecord.objects.has_been_sent(active_poll, "poll_closing_soon", other_user)
        assert not SentReminderRecord.objects.has_been_sent(active_poll, "other_type", other_user)


class TestProcessRemindersCommand:
    """Tests for process_reminders management command - poll reminders."""

    @pytest.mark.django_db
    def test_sends_poll_reminder_to_non_voters(self, active_poll_closing_soon, user, other_user, other_membership):
        """Non-voters receive POLL_CLOSING_SOON, admin (poll owner) does not if they haven't voted."""
        expected_member_count = active_poll_closing_soon.book_club.members.count()

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Both user (admin) and other_user (member) should be notified since neither voted
        assert mock_notify.call_count == expected_member_count
        notified_users = [call[0][0] for call in mock_notify.call_args_list]
        assert user in notified_users
        assert other_user in notified_users

    @pytest.mark.django_db
    def test_does_not_notify_voters(self, active_poll_closing_soon, user, other_user, other_membership):
        """Users who have already voted don't receive reminders."""
        # Create a vote for other_user
        option = active_poll_closing_soon.options.first()
        BookClubPollVote.objects.create_vote(
            poll=active_poll_closing_soon,
            user=other_user,
            option_ranks={option.id: 1},  # Vote for first option
        )

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Only user (admin) should be notified
        assert mock_notify.call_count == 1
        assert mock_notify.call_args[0][0] == user

    @pytest.mark.django_db
    def test_does_not_send_duplicate_poll_reminders(self, active_poll_closing_soon, user, other_membership):
        """Running twice doesn't send duplicate notifications."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")
            first_count = mock_notify.call_count

            call_command("process_reminders")
            second_count = mock_notify.call_count

        # Second run should not send any new notifications
        assert second_count == first_count

    @pytest.mark.django_db
    def test_skips_poll_outside_window(self, book_club, user, book):
        """Poll closing in 5 hours is not in the 2h15m window."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=2),
            poll_closes_at=timezone.now() + timedelta(hours=5),
            title="Far Future Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_skips_inactive_polls(self, book_club, user, book):
        """Closed/cancelled polls don't trigger reminders."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=2),
            poll_closes_at=timezone.now() + timedelta(hours=1),
            title="Closed Poll",
        )
        poll.status = BookClubPoll.Status.CLOSED
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_skips_past_polls(self, book_club, user, book):
        """Polls with close time in the past don't trigger reminders."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=5),
            poll_closes_at=timezone.now() - timedelta(hours=1),
            title="Past Poll",
        )
        # Force status to ACTIVE even though time has passed
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_handles_time_change_into_window(self, book_club, user, book, other_user, other_membership):
        """When poll time is changed into window, reminder is sent."""
        expected_member_count = book_club.members.count()

        # Create poll outside window
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=2),
            poll_closes_at=timezone.now() + timedelta(hours=5),
            title="Time Change Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")
            assert mock_notify.call_count == 0

        # Change time into window
        poll.poll_closes_at = timezone.now() + timedelta(hours=1)
        poll.save(update_fields=["poll_closes_at"])

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Now all members should be notified
        assert mock_notify.call_count == expected_member_count

    @pytest.mark.django_db
    def test_dry_run_does_not_send(self, active_poll_closing_soon, user, other_membership):
        """Dry run mode doesn't actually send notifications."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders", dry_run=True)

        mock_notify.assert_not_called()

        # And no records created
        assert SentReminderRecord.objects.count() == 0

    @pytest.mark.django_db
    def test_notification_context_includes_poll_and_book_club(self, active_poll_closing_soon, user, other_membership):
        """Notification context includes poll and book_club."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Check context of first notification
        context = mock_notify.call_args_list[0][0][2]
        assert "poll" in context
        assert "book_club" in context
        assert context["poll"] == active_poll_closing_soon
        assert context["book_club"] == active_poll_closing_soon.book_club


# Fixtures for poll reminder tests
@pytest.fixture
def active_poll_closing_soon(db, book_club, user, book):
    """An active poll closing in 1 hour (within reminder window)."""
    poll = BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() - timedelta(hours=2),
        poll_closes_at=timezone.now() + timedelta(hours=1),
        title="Closing Soon Poll",
    )
    # Add an option so poll is valid
    BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)
    # Manually set to ACTIVE
    poll.status = BookClubPoll.Status.ACTIVE
    poll.save(update_fields=["status"])
    return poll
