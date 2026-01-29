"""Management command to process reminder notifications.

This command checks for events that need reminder notifications:
- Poll suggestion windows closing within 2 hours (notify eligible suggesters who haven't suggested)
- Polls closing within 2 hours (notify eligible voters who haven't voted)
- Meeting proposals closing within 2 hours (notify non-responders)
- Meetings occurring within 1 day (notify all members)

Uses SentReminderRecord to track which users have been notified,
preventing duplicate notifications even if end times change.

This should be run periodically (every minute) via the scheduler.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import BookClubConfiguration, BookClubPoll, Meeting, MeetingProposal
from core.notifications import NotificationType, notify_user
from core.notifications.models import SentReminderRecord

if TYPE_CHECKING:
    from argparse import ArgumentParser


# Notification windows (with buffer for scan interval)
SUGGESTION_REMINDER_WINDOW = timedelta(hours=2, minutes=15)
POLL_REMINDER_WINDOW = timedelta(hours=2, minutes=15)
PROPOSAL_REMINDER_WINDOW = timedelta(hours=2, minutes=15)
MEETING_REMINDER_WINDOW = timedelta(days=1, minutes=15)


class Command(BaseCommand):
    """Django management command to process reminder notifications."""

    help = "Process and send reminder notifications for polls, proposals, and meetings"

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command arguments.

        Args:
            parser: The argument parser to add arguments to.
        """
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be sent without actually sending",
        )

    def handle(self, **options: bool) -> None:
        """Execute the command.

        Args:
            options: Command options including dry_run flag.
        """
        dry_run = options["dry_run"]

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN MODE - No notifications will be sent"))

        suggestion_count = self._process_suggestion_reminders(dry_run=dry_run)
        poll_count = self._process_poll_reminders(dry_run=dry_run)
        proposal_count = self._process_proposal_reminders(dry_run=dry_run)
        meeting_count = self._process_meeting_reminders(dry_run=dry_run)

        self._print_summary(
            dry_run=dry_run,
            suggestion_count=suggestion_count,
            poll_count=poll_count,
            proposal_count=proposal_count,
            meeting_count=meeting_count,
        )

    def _process_suggestion_reminders(self, *, dry_run: bool) -> int:
        """Send POLL_SUGGESTION_CLOSING_SOON to eligible suggesters who haven't suggested.

        Applies to DRAFT polls where:
        - poll_opens_at (suggestion window end) is within the reminder window
        - The suggester type is ONE_PER_MEMBER or PICK_X (not ADMIN_CONTROLLED)

        Args:
            dry_run: Whether this is a dry run.

        Returns:
            Number of notifications sent.
        """
        now = timezone.now()
        window_end = now + SUGGESTION_REMINDER_WINDOW

        # Find DRAFT polls with suggestion window ending soon
        polls = BookClubPoll.objects.filter(
            status=BookClubPoll.Status.DRAFT,
            poll_opens_at__lte=window_end,
            poll_opens_at__gt=now,  # Suggestion window hasn't ended yet
        ).select_related("book_club")

        sent_count = 0
        for poll in polls:
            config = poll.book_club.get_configuration()

            # Skip ADMIN_CONTROLLED polls - no reminders for regular members
            if not config or config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED:
                continue

            # Determine who should be reminded based on suggester type
            if config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.PICK_X:
                # Only selected suggestors should be reminded
                potential_suggesters = poll.selected_suggestors.all()
            else:
                # ONE_PER_MEMBER - all members are potential suggesters
                potential_suggesters = poll.book_club.members.all()

            # Filter to those who can still add an option (haven't suggested yet)
            for member in potential_suggesters:
                if not poll.can_user_add_option(member):
                    continue  # Already suggested or not eligible

                # Check if already notified
                if SentReminderRecord.objects.has_been_sent(poll, "suggestion_closing_soon", member):
                    continue

                if dry_run:
                    self.stdout.write(
                        f"Would send POLL_SUGGESTION_CLOSING_SOON to {member.username} for poll {poll.id}"
                    )
                    sent_count += 1
                    continue

                # Send notification
                context = {"poll": poll, "book_club": poll.book_club}
                if notify_user(member, NotificationType.POLL_SUGGESTION_CLOSING_SOON, context):
                    SentReminderRecord.objects.record_sent(poll, "suggestion_closing_soon", member)
                    sent_count += 1
                    self.stdout.write(f"Sent POLL_SUGGESTION_CLOSING_SOON to {member.username} for poll {poll.id}")

        return sent_count

    def _process_poll_reminders(self, *, dry_run: bool) -> int:
        """Send POLL_CLOSING_SOON to non-voters for polls closing soon.

        Args:
            dry_run: Whether this is a dry run.

        Returns:
            Number of notifications sent.
        """
        now = timezone.now()
        window_end = now + POLL_REMINDER_WINDOW

        # Find active polls closing within window
        polls = BookClubPoll.objects.filter(
            status=BookClubPoll.Status.ACTIVE,
            poll_closes_at__lte=window_end,
            poll_closes_at__gt=now,  # Not yet closed
        ).select_related("book_club")

        sent_count = 0
        for poll in polls:
            # Get non-voters
            voters = poll.votes.values_list("user_id", flat=True)
            non_voters = poll.book_club.members.exclude(id__in=voters)

            for member in non_voters:
                # Check if user is eligible to vote
                can_vote, _ = poll.book_club.can_user_vote(member)
                if not can_vote:
                    continue

                # Check if already notified
                if SentReminderRecord.objects.has_been_sent(poll, "poll_closing_soon", member):
                    continue

                if dry_run:
                    self.stdout.write(f"Would send POLL_CLOSING_SOON to {member.username} for poll {poll.id}")
                    sent_count += 1
                    continue

                # Send notification
                context = {"poll": poll, "book_club": poll.book_club}
                if notify_user(member, NotificationType.POLL_CLOSING_SOON, context):
                    SentReminderRecord.objects.record_sent(poll, "poll_closing_soon", member)
                    sent_count += 1
                    self.stdout.write(f"Sent POLL_CLOSING_SOON to {member.username} for poll {poll.id}")

        return sent_count

    def _process_proposal_reminders(self, *, dry_run: bool) -> int:
        """Send MEETING_PROPOSAL_CLOSING_SOON to non-responders for proposals closing soon.

        Args:
            dry_run: Whether this is a dry run.

        Returns:
            Number of notifications sent.
        """
        now = timezone.now()
        window_end = now + PROPOSAL_REMINDER_WINDOW

        # Find open proposals closing within window
        proposals = MeetingProposal.objects.filter(
            status=MeetingProposal.Status.OPEN,
            closes_at__lte=window_end,
            closes_at__gt=now,  # Not yet closed
        ).select_related("book_club")

        sent_count = 0
        for proposal in proposals:
            # Get non-responders (users who have not submitted any availability)
            responders = proposal.availabilities.values_list("user_id", flat=True).distinct()
            non_responders = proposal.book_club.members.exclude(id__in=responders)

            for member in non_responders:
                # Check if already notified
                if SentReminderRecord.objects.has_been_sent(proposal, "proposal_closing_soon", member):
                    continue

                if dry_run:
                    self.stdout.write(
                        f"Would send MEETING_PROPOSAL_CLOSING_SOON to {member.username} for proposal {proposal.id}"
                    )
                    sent_count += 1
                    continue

                # Send notification
                context = {"proposal": proposal, "book_club": proposal.book_club}
                if notify_user(member, NotificationType.MEETING_PROPOSAL_CLOSING_SOON, context):
                    SentReminderRecord.objects.record_sent(proposal, "proposal_closing_soon", member)
                    sent_count += 1
                    self.stdout.write(
                        f"Sent MEETING_PROPOSAL_CLOSING_SOON to {member.username} for proposal {proposal.id}"
                    )

        return sent_count

    def _process_meeting_reminders(self, *, dry_run: bool) -> int:
        """Send MEETING_REMINDER to all members for meetings happening soon.

        Args:
            dry_run: Whether this is a dry run.

        Returns:
            Number of notifications sent.
        """
        now = timezone.now()
        window_end = now + MEETING_REMINDER_WINDOW

        # Find meetings happening within window
        meetings = Meeting.objects.filter(
            meeting_at__lte=window_end,
            meeting_at__gt=now,  # Not yet happened
        ).select_related("book_club", "book")

        sent_count = 0
        for meeting in meetings:
            # Notify all members
            for member in meeting.book_club.members.all():
                # Check if already notified
                if SentReminderRecord.objects.has_been_sent(meeting, "meeting_reminder", member):
                    continue

                if dry_run:
                    self.stdout.write(f"Would send MEETING_REMINDER to {member.username} for meeting {meeting.id}")
                    sent_count += 1
                    continue

                # Send notification
                context = {"meeting": meeting, "book_club": meeting.book_club}
                if notify_user(member, NotificationType.MEETING_REMINDER, context):
                    SentReminderRecord.objects.record_sent(meeting, "meeting_reminder", member)
                    sent_count += 1
                    self.stdout.write(f"Sent MEETING_REMINDER to {member.username} for meeting {meeting.id}")

        return sent_count

    def _print_summary(
        self,
        *,
        dry_run: bool,
        suggestion_count: int,
        poll_count: int,
        proposal_count: int,
        meeting_count: int,
    ) -> None:
        """Print summary of processed reminders.

        Args:
            dry_run: Whether this is a dry run.
            suggestion_count: Number of suggestion reminders sent.
            poll_count: Number of poll reminders sent.
            proposal_count: Number of proposal reminders sent.
            meeting_count: Number of meeting reminders sent.
        """
        total = suggestion_count + poll_count + proposal_count + meeting_count

        if total > 0:
            action = "Would send" if dry_run else "Sent"
            self.stdout.write(
                self.style.SUCCESS(
                    f"\n{action} {total} reminder(s): "
                    f"{suggestion_count} suggestion closing, {poll_count} poll closing, "
                    f"{proposal_count} proposal closing, {meeting_count} meeting"
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("No reminders to send"))
