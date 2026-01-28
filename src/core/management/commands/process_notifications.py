"""Management command to process scheduled notifications.

This command checks for scheduled notifications and:
- Sends notifications whose send_at time has passed
- For club-wide notifications, filters recipients appropriately (e.g., non-voters for poll reminders)

This can be run periodically via cron alongside process_polls.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand

from core.models import BookClubPoll, Meeting, MeetingProposal
from core.notifications import notify_book_club, notify_user
from core.notifications.models import ScheduledNotification
from core.notifications.types import NotificationType

if TYPE_CHECKING:
    from argparse import ArgumentParser


class Command(BaseCommand):
    """Django management command to process scheduled notifications."""

    help = "Process and send scheduled notifications"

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

        pending = ScheduledNotification.objects.pending()
        sent_count = 0
        skipped_count = 0

        for notification in pending:
            try:
                count = self._send_notification(notification, dry_run=dry_run)
                sent_count += count
                if not dry_run:
                    notification.mark_sent()
            except Exception as e:  # noqa: BLE001
                self.stdout.write(self.style.ERROR(f"Error processing notification {notification.id}: {e}"))
                skipped_count += 1

        self._print_summary(dry_run=dry_run, sent=sent_count, skipped=skipped_count)

    def _send_notification(self, scheduled: ScheduledNotification, *, dry_run: bool) -> int:
        """Send a scheduled notification.

        Args:
            scheduled: The scheduled notification to send.
            dry_run: Whether this is a dry run.

        Returns:
            Number of notifications sent.
        """
        notification_type = NotificationType(scheduled.notification_type)
        context = self._build_context(scheduled)

        if dry_run:
            target = scheduled.user.username if scheduled.user else f"all members of {scheduled.book_club.name}"
            self.stdout.write(f"Would send {notification_type.value} to {target}")
            return 1

        # Handle special cases for reminder notifications (only notify users who haven't acted)
        if notification_type == NotificationType.POLL_CLOSING_SOON:
            return self._send_poll_closing_reminder(scheduled, context)
        if notification_type == NotificationType.MEETING_PROPOSAL_CLOSING_SOON:
            return self._send_proposal_closing_reminder(scheduled, context)

        # Standard notification
        if scheduled.user:
            success = notify_user(scheduled.user, notification_type, context)
            return 1 if success else 0
        return notify_book_club(scheduled.book_club, notification_type, context)

    def _build_context(self, scheduled: ScheduledNotification) -> dict:
        """Build context dict from scheduled notification.

        Args:
            scheduled: The scheduled notification.

        Returns:
            Context dict with resolved objects.
        """
        context: dict = {"book_club": scheduled.book_club}
        json_context = scheduled.context_json

        if "poll_id" in json_context:
            context["poll"] = BookClubPoll.objects.get(id=json_context["poll_id"])
        if "proposal_id" in json_context:
            context["proposal"] = MeetingProposal.objects.get(id=json_context["proposal_id"])
        if "meeting_id" in json_context:
            context["meeting"] = Meeting.objects.get(id=json_context["meeting_id"])

        return context

    def _send_poll_closing_reminder(
        self,
        scheduled: ScheduledNotification,
        context: dict,
    ) -> int:
        """Send poll closing reminder only to non-voters.

        Args:
            scheduled: The scheduled notification.
            context: The notification context.

        Returns:
            Number of notifications sent.
        """
        poll: BookClubPoll = context["poll"]

        # Skip if poll is no longer active
        if poll.status != BookClubPoll.Status.ACTIVE:
            self.stdout.write(
                self.style.WARNING(f"Skipping poll closing reminder - poll {poll.id} is no longer active")
            )
            return 0

        # Get users who haven't voted
        voters = poll.votes.values_list("user_id", flat=True)
        non_voters = scheduled.book_club.members.exclude(id__in=voters)

        sent_count = 0
        for user in non_voters:
            if notify_user(user, NotificationType.POLL_CLOSING_SOON, context):
                sent_count += 1

        self.stdout.write(f"Sent poll closing reminder to {sent_count} non-voters for poll {poll.id}")
        return sent_count

    def _send_proposal_closing_reminder(
        self,
        scheduled: ScheduledNotification,
        context: dict,
    ) -> int:
        """Send meeting proposal closing reminder only to non-responders.

        Args:
            scheduled: The scheduled notification.
            context: The notification context.

        Returns:
            Number of notifications sent.
        """
        proposal: MeetingProposal = context["proposal"]

        # Skip if proposal is no longer open
        if proposal.status != MeetingProposal.Status.OPEN:
            self.stdout.write(
                self.style.WARNING(f"Skipping proposal closing reminder - proposal {proposal.id} is no longer open")
            )
            return 0

        # Get users who haven't responded
        responders = proposal.availabilities.values_list("user_id", flat=True).distinct()
        non_responders = scheduled.book_club.members.exclude(id__in=responders)

        sent_count = 0
        for user in non_responders:
            if notify_user(user, NotificationType.MEETING_PROPOSAL_CLOSING_SOON, context):
                sent_count += 1

        self.stdout.write(f"Sent proposal closing reminder to {sent_count} non-responders for proposal {proposal.id}")
        return sent_count

    def _print_summary(self, *, dry_run: bool, sent: int, skipped: int) -> None:
        """Print summary of processed notifications.

        Args:
            dry_run: Whether this is a dry run.
            sent: Number of notifications sent.
            skipped: Number of notifications skipped due to errors.
        """
        if sent > 0 or skipped > 0:
            self.stdout.write(
                self.style.SUCCESS(
                    f"\n{'Would send' if dry_run else 'Sent'} {sent} notification(s)"
                    + (f", {skipped} skipped due to errors" if skipped else "")
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("No pending notifications to process"))
