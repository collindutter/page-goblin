"""Tests for reminder notification processing."""

from __future__ import annotations

import zoneinfo
from datetime import datetime, timedelta
from datetime import time as dt_time
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.utils import timezone

from core.models import (
    Book,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
    BookClubRating,
    Meeting,
    MeetingAvailability,
    MeetingProposal,
)
from core.notifications import NotificationType
from core.notifications.messages import get_message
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
    def test_does_not_retry_when_user_has_no_subscription(self, active_poll_closing_soon, user, other_membership):
        """Users without push subscriptions are not retried every run (no_subscription returns False)."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=False) as mock_notify:
            call_command("process_reminders")
            first_count = mock_notify.call_count

            call_command("process_reminders")
            second_count = mock_notify.call_count

        # Second run should not retry users even though notify_user returned False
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


class TestProcessRemindersCommandProposals:
    """Tests for process_reminders management command - proposal reminders."""

    @pytest.mark.django_db
    def test_sends_proposal_reminder_to_non_responders(
        self, open_proposal_closing_soon, user, other_user, other_membership
    ):
        """Non-responders receive MEETING_PROPOSAL_CLOSING_SOON."""
        expected_member_count = open_proposal_closing_soon.book_club.members.count()

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Both members should be notified since neither responded
        assert mock_notify.call_count == expected_member_count
        notified_users = [call[0][0] for call in mock_notify.call_args_list]
        assert user in notified_users
        assert other_user in notified_users

    @pytest.mark.django_db
    def test_does_not_notify_responders(self, open_proposal_closing_soon, user, other_user, other_membership):
        """Users who have submitted availability don't receive reminders."""
        # Create an availability response for other_user
        time_slots = open_proposal_closing_soon.get_time_slots()
        first_slot = next(iter(time_slots))
        MeetingAvailability.objects.create(
            proposal=open_proposal_closing_soon,
            user=other_user,
            datetime=first_slot,
            availability_level=MeetingAvailability.AvailabilityLevel.AVAILABLE,
        )

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Only user (admin) should be notified
        assert mock_notify.call_count == 1
        assert mock_notify.call_args[0][0] == user

    @pytest.mark.django_db
    def test_does_not_send_duplicate_proposal_reminders(self, open_proposal_closing_soon, user, other_membership):
        """Running twice doesn't send duplicate notifications."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")
            first_count = mock_notify.call_count

            call_command("process_reminders")
            second_count = mock_notify.call_count

        # Second run should not send any new notifications
        assert second_count == first_count

    @pytest.mark.django_db
    def test_skips_proposal_outside_window(self, book_club, user):
        """Proposal closing in 5 hours is not in the 2h15m window."""
        start_date = timezone.now().date()
        selected_dates = [(start_date + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(3)]
        proposal = MeetingProposal.objects.create_with_slots(
            book_club=book_club,
            created_by=user,
            title="Far Future Proposal",
            description="",
            selected_dates=selected_dates,
            time_start=dt_time(19, 0),
            time_end=dt_time(21, 0),
            closes_at=timezone.now() + timedelta(hours=5),
        )
        proposal.status = MeetingProposal.Status.OPEN
        proposal.save(update_fields=["status"])

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_skips_non_open_proposals(self, book_club, user):
        """Closed/scheduled proposals don't trigger reminders."""
        start_date = timezone.now().date()
        selected_dates = [(start_date + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(3)]
        proposal = MeetingProposal.objects.create_with_slots(
            book_club=book_club,
            created_by=user,
            title="Closed Proposal",
            description="",
            selected_dates=selected_dates,
            time_start=dt_time(19, 0),
            time_end=dt_time(21, 0),
            closes_at=timezone.now() + timedelta(hours=1),
        )
        proposal.status = MeetingProposal.Status.CLOSED
        proposal.save(update_fields=["status"])

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_notification_context_includes_proposal_and_book_club(
        self, open_proposal_closing_soon, user, other_membership
    ):
        """Notification context includes proposal and book_club."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Check context of first notification
        context = mock_notify.call_args_list[0][0][2]
        assert "proposal" in context
        assert "book_club" in context
        assert context["proposal"] == open_proposal_closing_soon
        assert context["book_club"] == open_proposal_closing_soon.book_club


class TestProcessRemindersCommandMeetings:
    """Tests for process_reminders management command - meeting reminders."""

    @pytest.mark.django_db
    def test_sends_meeting_reminder_to_all_members(self, meeting_tomorrow, user, other_user, other_membership):
        """All members receive MEETING_REMINDER for upcoming meetings."""
        expected_member_count = meeting_tomorrow.book_club.members.count()

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Filter for MEETING_REMINDER calls only (excludes RATE_BOOK_BEFORE_MEETING)
        meeting_reminder_calls = [
            call for call in mock_notify.call_args_list if call[0][1] == NotificationType.MEETING_REMINDER
        ]
        assert len(meeting_reminder_calls) == expected_member_count
        notified_users = [call[0][0] for call in meeting_reminder_calls]
        assert user in notified_users
        assert other_user in notified_users

    @pytest.mark.django_db
    def test_does_not_send_duplicate_meeting_reminders(self, meeting_tomorrow, user, other_membership):
        """Running twice doesn't send duplicate notifications."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")
            first_count = mock_notify.call_count

            call_command("process_reminders")
            second_count = mock_notify.call_count

        # Second run should not send any new notifications
        assert second_count == first_count

    @pytest.mark.django_db
    def test_skips_meeting_outside_window(self, book_club, user, book):
        """Meeting in 3 days is not in the 1d15m window."""
        Meeting.objects.create(
            book_club=book_club,
            in_charge_user=user,
            book=book,
            meeting_at=timezone.now() + timedelta(days=3),
            meeting_location="Test Location",
        )

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_skips_past_meetings(self, book_club, user, book):
        """Meetings that have already happened don't trigger reminders."""
        Meeting.objects.create(
            book_club=book_club,
            in_charge_user=user,
            book=book,
            meeting_at=timezone.now() - timedelta(hours=1),
            meeting_location="Test Location",
        )

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_notification_context_includes_meeting_and_book_club(self, meeting_tomorrow, user, other_membership):
        """Notification context includes meeting and book_club."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Check context of first notification
        context = mock_notify.call_args_list[0][0][2]
        assert "meeting" in context
        assert "book_club" in context
        assert context["meeting"] == meeting_tomorrow
        assert context["book_club"] == meeting_tomorrow.book_club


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


# Fixtures for proposal reminder tests
@pytest.fixture
def open_proposal_closing_soon(db, book_club, user):
    """An open proposal closing in 1 hour (within reminder window)."""
    start_date = timezone.now().date()
    selected_dates = [(start_date + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(3)]
    proposal = MeetingProposal.objects.create_with_slots(
        book_club=book_club,
        created_by=user,
        title="Closing Soon Proposal",
        description="Test proposal",
        selected_dates=selected_dates,
        time_start=dt_time(19, 0),
        time_end=dt_time(21, 0),
        closes_at=timezone.now() + timedelta(hours=1),
    )
    # Manually set to OPEN
    proposal.status = MeetingProposal.Status.OPEN
    proposal.save(update_fields=["status"])
    return proposal


# Fixtures for meeting reminder tests
@pytest.fixture
def meeting_tomorrow(db, book_club, user, book):
    """A meeting happening in 20 hours (within 1 day reminder window)."""
    return Meeting.objects.create(
        book_club=book_club,
        in_charge_user=user,
        book=book,
        meeting_at=timezone.now() + timedelta(hours=20),
        meeting_location="Test Location",
    )


# Fixtures for suggestion reminder tests
@pytest.fixture
def draft_poll_suggestions_closing_soon(db, book_club, user, book_club_config):
    """A draft poll with suggestion window closing in 1 hour."""
    return BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() + timedelta(hours=1),  # Suggestions close in 1 hour
        poll_closes_at=timezone.now() + timedelta(days=3),
        title="Suggestions Closing Soon Poll",
    )
    # Poll stays as DRAFT (suggestion phase)


class TestProcessRemindersCommandSuggestions:
    """Tests for process_reminders management command - suggestion reminders."""

    @pytest.mark.django_db
    def test_sends_suggestion_reminder_one_per_member(
        self, draft_poll_suggestions_closing_soon, book_club_config, user, other_user, other_membership
    ):
        """ONE_PER_MEMBER: Non-suggesters receive POLL_SUGGESTION_CLOSING_SOON."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        expected_member_count = draft_poll_suggestions_closing_soon.book_club.members.count()

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Both members should be notified since neither suggested
        assert mock_notify.call_count == expected_member_count
        notified_users = [call[0][0] for call in mock_notify.call_args_list]
        assert user in notified_users
        assert other_user in notified_users

    @pytest.mark.django_db
    def test_sends_suggestion_reminder_pick_x(
        self, draft_poll_suggestions_closing_soon, book_club_config, user, other_user, other_membership
    ):
        """PICK_X: Only selected suggestors receive POLL_SUGGESTION_CLOSING_SOON."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 2
        book_club_config.save()

        # Select only other_user as a suggester
        draft_poll_suggestions_closing_soon.selected_suggestors.add(other_user)

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Only other_user (selected suggester) should be notified
        assert mock_notify.call_count == 1
        assert mock_notify.call_args[0][0] == other_user

    @pytest.mark.django_db
    def test_skips_admin_controlled_polls(
        self, draft_poll_suggestions_closing_soon, book_club_config, user, other_membership
    ):
        """ADMIN_CONTROLLED: No suggestion reminders are sent."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        book_club_config.save()

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_does_not_notify_users_who_already_suggested(
        self, draft_poll_suggestions_closing_soon, book_club_config, user, other_user, other_membership
    ):
        """Users who already added an option don't receive reminders."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        # Create a book and add suggestion from other_user
        test_book = Book.objects.create(title="Test Suggestion", author="Test Author", page_count=200)
        BookClubPollOption.objects.create(
            poll=draft_poll_suggestions_closing_soon, book=test_book, option_index=1, added_by_user=other_user
        )

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Only user (who hasn't suggested) should be notified
        assert mock_notify.call_count == 1
        assert mock_notify.call_args[0][0] == user

    @pytest.mark.django_db
    def test_does_not_send_duplicate_suggestion_reminders(
        self, draft_poll_suggestions_closing_soon, book_club_config, user, other_membership
    ):
        """Running twice doesn't send duplicate notifications."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")
            first_count = mock_notify.call_count

            call_command("process_reminders")
            second_count = mock_notify.call_count

        # Second run should not send any new notifications
        assert second_count == first_count

    @pytest.mark.django_db
    def test_skips_poll_outside_suggestion_window(self, book_club, user, book_club_config, other_membership):
        """Poll with suggestion window ending in 5 hours is not in the 2h15m window."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=5),  # Far in future
            poll_closes_at=timezone.now() + timedelta(days=7),
            title="Far Future Poll",
        )

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_skips_active_polls(self, book_club, user, book, book_club_config, other_membership):
        """ACTIVE polls (in voting phase) don't trigger suggestion reminders."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(hours=1),  # Close soon (would trigger POLL_CLOSING_SOON)
            title="Active Poll",
        )
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        # Should only get POLL_CLOSING_SOON notifications, not POLL_SUGGESTION_CLOSING_SOON
        for call in mock_notify.call_args_list:
            notification_type = call[0][1]
            assert notification_type.value != "poll_suggestion_closing_soon"


class TestTimeChangeSignalHandlers:
    """Tests for signal handlers that trigger immediate notifications on time changes."""

    @pytest.mark.django_db
    def test_poll_time_shortened_triggers_immediate_notification(
        self, book_club, user, book, other_user, other_membership
    ):
        """Changing poll close time to within 1 hour triggers immediate notification."""
        # Create poll closing in 5 hours (outside immediate window)
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=2),
            poll_closes_at=timezone.now() + timedelta(hours=5),
            title="Time Change Test Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        # Change time to within 1 hour (triggers signal handler)
        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            poll.poll_closes_at = timezone.now() + timedelta(minutes=30)
            poll.save(update_fields=["poll_closes_at"])

        # All non-voters should be notified
        expected_member_count = book_club.members.count()
        assert mock_notify.call_count == expected_member_count

    @pytest.mark.django_db
    def test_poll_time_extended_does_not_trigger_immediate(self, book_club, user, book, other_membership):
        """Extending poll close time doesn't trigger immediate notification."""
        # Create poll closing in 30 minutes
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=2),
            poll_closes_at=timezone.now() + timedelta(minutes=30),
            title="Time Extend Test Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        # Clear any notifications from initial save
        SentReminderRecord.objects.all().delete()

        # Extend time to 5 hours from now
        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            poll.poll_closes_at = timezone.now() + timedelta(hours=5)
            poll.save(update_fields=["poll_closes_at"])

        # No notifications should be sent (time was extended, not shortened)
        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_inactive_poll_time_change_does_not_trigger(self, book_club, user, book, other_membership):
        """Changing time on inactive poll doesn't trigger notification."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=2),
            poll_closes_at=timezone.now() + timedelta(hours=5),
            title="Inactive Poll",
        )
        poll.status = BookClubPoll.Status.CLOSED
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            poll.poll_closes_at = timezone.now() + timedelta(minutes=30)
            poll.save(update_fields=["poll_closes_at"])

        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_proposal_time_shortened_triggers_immediate_notification(
        self, book_club, user, other_user, other_membership
    ):
        """Changing proposal close time to within 1 hour triggers immediate notification."""
        start_date = timezone.now().date()
        selected_dates = [(start_date + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(3)]
        proposal = MeetingProposal.objects.create_with_slots(
            book_club=book_club,
            created_by=user,
            title="Time Change Test Proposal",
            description="",
            selected_dates=selected_dates,
            time_start=dt_time(19, 0),
            time_end=dt_time(21, 0),
            closes_at=timezone.now() + timedelta(hours=5),
        )
        proposal.status = MeetingProposal.Status.OPEN
        proposal.save(update_fields=["status"])

        # Change time to within 1 hour
        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            proposal.closes_at = timezone.now() + timedelta(minutes=30)
            proposal.save(update_fields=["closes_at"])

        # All non-responders should be notified
        expected_member_count = book_club.members.count()
        assert mock_notify.call_count == expected_member_count

    @pytest.mark.django_db
    def test_meeting_time_shortened_triggers_immediate_notification(
        self, book_club, user, book, other_user, other_membership
    ):
        """Changing meeting time to within 2 hours triggers immediate notification."""
        meeting = Meeting.objects.create(
            book_club=book_club,
            in_charge_user=user,
            book=book,
            meeting_at=timezone.now() + timedelta(days=3),
            meeting_location="Test Location",
        )

        # Change time to within 2 hours
        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            meeting.meeting_at = timezone.now() + timedelta(hours=1)
            meeting.save(update_fields=["meeting_at"])

        # All members should be notified
        expected_member_count = book_club.members.count()
        assert mock_notify.call_count == expected_member_count

    @pytest.mark.django_db
    def test_signal_respects_sent_reminder_records(self, book_club, user, book, other_user, other_membership):
        """Signal handler doesn't re-notify users who already received reminder."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() - timedelta(hours=2),
            poll_closes_at=timezone.now() + timedelta(hours=5),
            title="Already Notified Poll",
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])
        BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)

        # Mark one user as already notified
        SentReminderRecord.objects.record_sent(poll, "poll_closing_soon", other_user)

        # Change time to within 1 hour
        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            poll.poll_closes_at = timezone.now() + timedelta(minutes=30)
            poll.save(update_fields=["poll_closes_at"])

        # Only user (not other_user) should be notified
        assert mock_notify.call_count == 1
        assert mock_notify.call_args[0][0] == user

    @pytest.mark.django_db
    def test_suggestion_time_shortened_triggers_immediate_notification(
        self, book_club, book_club_config, user, other_user, other_membership
    ):
        """Changing poll_opens_at to within 1 hour triggers immediate suggestion notification."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        # Refresh book_club to pick up config changes
        book_club.refresh_from_db()

        # Create DRAFT poll with suggestion window ending in 5 hours
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=5),
            poll_closes_at=timezone.now() + timedelta(days=7),
            title="Suggestion Time Change Poll",
        )
        # Keep as DRAFT

        # Change poll_opens_at to within 1 hour
        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            poll.poll_opens_at = timezone.now() + timedelta(minutes=30)
            poll.save(update_fields=["poll_opens_at"])

        # All members who can suggest should be notified
        expected_member_count = book_club.members.count()
        assert mock_notify.call_count == expected_member_count

    @pytest.mark.django_db
    def test_suggestion_time_change_skips_admin_controlled(self, book_club, book_club_config, user, other_membership):
        """ADMIN_CONTROLLED polls don't trigger suggestion reminders on time change."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        book_club_config.save()

        # Refresh book_club to pick up config changes
        book_club.refresh_from_db()

        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=5),
            poll_closes_at=timezone.now() + timedelta(days=7),
            title="Admin Controlled Poll",
        )

        with patch("core.signals.notify_user", return_value=True) as mock_notify:
            poll.poll_opens_at = timezone.now() + timedelta(minutes=30)
            poll.save(update_fields=["poll_opens_at"])

        mock_notify.assert_not_called()


class TestMeetingReminderMessageContent:
    """Tests for meeting reminder message 'today' vs 'tomorrow' wording."""

    FROZEN_NOW = datetime(2025, 6, 15, 10, 0, 0, tzinfo=zoneinfo.ZoneInfo("UTC"))

    @pytest.mark.django_db
    def test_meeting_reminder_says_today_when_meeting_is_today(self, book_club, user, book):
        """Meeting later today should produce 'Today' in title and body."""
        meeting_at = datetime(2025, 6, 15, 19, 0, 0, tzinfo=zoneinfo.ZoneInfo("UTC"))
        meeting = Meeting.objects.create(
            book_club=book_club,
            in_charge_user=user,
            book=book,
            meeting_at=meeting_at,
            meeting_location="Test Location",
            timezone="UTC",
        )
        with patch("core.notifications.messages.timezone.now", return_value=self.FROZEN_NOW):
            msg = get_message(NotificationType.MEETING_REMINDER, {"meeting": meeting, "book_club": book_club})
        assert "Today" in msg.title
        assert "today" in msg.body

    @pytest.mark.django_db
    def test_meeting_reminder_says_tomorrow_when_meeting_is_tomorrow(self, book_club, user, book):
        """Meeting tomorrow should produce 'Tomorrow' in title and body."""
        meeting_at = datetime(2025, 6, 16, 19, 0, 0, tzinfo=zoneinfo.ZoneInfo("UTC"))
        meeting = Meeting.objects.create(
            book_club=book_club,
            in_charge_user=user,
            book=book,
            meeting_at=meeting_at,
            meeting_location="Test Location",
            timezone="UTC",
        )
        with patch("core.notifications.messages.timezone.now", return_value=self.FROZEN_NOW):
            msg = get_message(NotificationType.MEETING_REMINDER, {"meeting": meeting, "book_club": book_club})
        assert "Tomorrow" in msg.title
        assert "tomorrow" in msg.body

    @pytest.mark.django_db
    def test_rate_book_says_today_when_meeting_is_today(self, book_club, user, book):
        """Rate book reminder for today's meeting should say 'today's meeting'."""
        meeting_at = datetime(2025, 6, 15, 19, 0, 0, tzinfo=zoneinfo.ZoneInfo("UTC"))
        meeting = Meeting.objects.create(
            book_club=book_club,
            in_charge_user=user,
            book=book,
            meeting_at=meeting_at,
            meeting_location="Test Location",
            timezone="UTC",
        )
        with patch("core.notifications.messages.timezone.now", return_value=self.FROZEN_NOW):
            msg = get_message(NotificationType.RATE_BOOK_BEFORE_MEETING, {"meeting": meeting, "book_club": book_club})
        assert "today's meeting" in msg.body

    @pytest.mark.django_db
    def test_rate_book_says_tomorrow_when_meeting_is_tomorrow(self, book_club, user, book):
        """Rate book reminder for tomorrow's meeting should say 'tomorrow's meeting'."""
        meeting_at = datetime(2025, 6, 16, 19, 0, 0, tzinfo=zoneinfo.ZoneInfo("UTC"))
        meeting = Meeting.objects.create(
            book_club=book_club,
            in_charge_user=user,
            book=book,
            meeting_at=meeting_at,
            meeting_location="Test Location",
            timezone="UTC",
        )
        with patch("core.notifications.messages.timezone.now", return_value=self.FROZEN_NOW):
            msg = get_message(NotificationType.RATE_BOOK_BEFORE_MEETING, {"meeting": meeting, "book_club": book_club})
        assert "tomorrow's meeting" in msg.body


class TestPromisedBookReminders:
    """A day after the meeting, members who promised to finish the book and haven't rated it get a nudge."""

    @pytest.fixture
    def promised(self, book_club, user, other_user, other_membership, book):
        """other_user promised to finish the club's current book, which a meeting covered."""
        book_club.set_current_book(book=book, set_by_user=user)
        book_club.promise_to_finish_current_book(other_user)
        return book_club

    def meeting(self, book_club, user, book, *, ago: timedelta) -> Meeting:
        """A meeting about the book that happened this long ago."""
        return Meeting.objects.create(
            book_club=book_club, book=book, meeting_at=timezone.now() - ago, in_charge_user=user
        )

    def reminded(self) -> list:
        """Run the reminders and return who was sent PROMISED_BOOK_NOT_RATED."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")
        return [c[0][0] for c in mock_notify.call_args_list if c[0][1] == NotificationType.PROMISED_BOOK_NOT_RATED]

    @pytest.mark.django_db
    def test_reminds_member_who_promised_and_has_not_rated(self, promised, user, other_user, book):
        """Only the member with an open promise is reminded, not everyone who hasn't rated."""
        self.meeting(promised, user, book, ago=timedelta(days=1, hours=1))

        assert self.reminded() == [other_user]

    @pytest.mark.django_db
    def test_reminds_only_once(self, promised, user, other_user, book):
        """The reminder goes out once per meeting."""
        self.meeting(promised, user, book, ago=timedelta(days=2))

        assert self.reminded() == [other_user]
        assert self.reminded() == []

    @pytest.mark.django_db
    def test_no_reminder_once_rated(self, promised, user, other_user, book):
        """A member who rated the book has kept the promise."""
        BookClubRating.objects.create(book_club=promised, book=book, rated_by_user=other_user, rating=4)
        self.meeting(promised, user, book, ago=timedelta(days=2))

        assert self.reminded() == []

    @pytest.mark.django_db
    def test_progress_only_row_still_gets_reminder(self, promised, user, other_user, book):
        """Logging reading progress without a rating doesn't keep the promise."""
        BookClubRating.objects.create(book_club=promised, book=book, rated_by_user=other_user, reading_progress=60)
        self.meeting(promised, user, book, ago=timedelta(days=2))

        assert self.reminded() == [other_user]

    @pytest.mark.django_db
    @pytest.mark.parametrize("ago", [timedelta(hours=12), timedelta(days=8), timedelta(days=-1)])
    def test_no_reminder_too_soon_too_late_or_before_meeting(self, promised, user, book, ago):
        """Nothing goes out until a day after the meeting, nor for meetings more than a week past."""
        self.meeting(promised, user, book, ago=ago)

        assert self.reminded() == []

    @pytest.mark.django_db
    def test_no_reminder_for_former_member(self, promised, user, other_user, book):
        """Someone who left the club isn't reminded."""
        promised.memberships.get(user=other_user).delete()
        self.meeting(promised, user, book, ago=timedelta(days=2))

        assert self.reminded() == []

    @pytest.mark.django_db
    def test_reminder_message_links_to_the_book(self, promised, user, book):
        """The reminder says what was promised and opens the book page to rate it."""
        meeting = self.meeting(promised, user, book, ago=timedelta(days=2))

        message = get_message(NotificationType.PROMISED_BOOK_NOT_RATED, {"meeting": meeting, "book_club": promised})

        assert "You promised to finish Test Book" in message.body
        assert message.url == f"/book-clubs/{promised.id}/books/{book.id}/"


class TestPollReminderForMembersWhoCanPromise:
    """The poll closing-soon reminder reaches members who can vote by promising to finish the current book."""

    @pytest.fixture
    def still_reading(self, book_club, user, other_membership, second_book):
        """Club whose rule is "rate the current book before voting", with other_user still reading it."""
        book_club.set_current_book(book=second_book, set_by_user=user)
        config = book_club.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK
        config.save()
        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, rating=4)
        return book_club

    def notified(self) -> list:
        """Run the reminders and return who was sent POLL_CLOSING_SOON."""
        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")
        return [c[0][0] for c in mock_notify.call_args_list if c[0][1] == NotificationType.POLL_CLOSING_SOON]

    @pytest.mark.django_db
    def test_member_still_reading_gets_reminder(self, still_reading, active_poll_closing_soon, user, other_user):
        """A member who hasn't rated the current book can vote by promising, so they're reminded."""
        assert not still_reading.can_user_vote(other_user)[0]

        assert sorted(u.username for u in self.notified()) == sorted([user.username, other_user.username])

    @pytest.mark.django_db
    def test_member_promise_cannot_help_is_skipped(self, still_reading, active_poll_closing_soon, user, other_user):
        """When a promise wouldn't let the member vote (here, bad standing), they still get no reminder."""
        config = still_reading.get_configuration()
        config.restrict_voting_bad_standing = True
        config.save()
        membership = still_reading.memberships.get(user=other_user)
        membership.status = BookClubMembership.Status.BAD
        membership.save()

        assert self.notified() == [user]

    @pytest.mark.django_db
    def test_member_who_voted_on_a_promise_is_not_reminded(
        self, still_reading, active_poll_closing_soon, user, other_user
    ):
        """Once they've voted on a promise, they're a voter like any other."""
        still_reading.promise_to_finish_current_book(other_user)
        option = active_poll_closing_soon.options.first()
        BookClubPollVote.objects.create_vote(
            poll=active_poll_closing_soon, user=other_user, option_ranks={option.id: 1}
        )

        assert self.notified() == [user]
