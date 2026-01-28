"""Management command to process poll status transitions.

This command checks all polls and:
- Transitions DRAFT polls to ACTIVE (if they have options) or CANCELLED (if no options)
- Transitions ACTIVE polls to CLOSED when their end time has passed
- Sends push notifications for poll status changes

This can be run periodically via cron for proactive poll status management.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import BookClubPoll
from core.notifications import NotificationType, notify_book_club, schedule_notification

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from datetime import datetime


class Command(BaseCommand):
    """Django management command to process poll status transitions."""

    help = "Process poll status transitions (draft→active/canceled, active→closed)"

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command arguments.

        Args:
            parser: The argument parser to add arguments to.
        """
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be changed without making changes",
        )

    def handle(self, **options: bool) -> None:
        """Execute the command.

        Args:
            options: Command options including dry_run flag.
        """
        dry_run = options["dry_run"]

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN MODE - No changes will be made"))

        # Process all poll status transitions using the model's method
        now = timezone.now()
        polls_to_activate, polls_to_cancel, polls_to_close = self._process_all_polls(dry_run=dry_run, now=now)

        # Summary
        self._print_summary(
            dry_run=dry_run, activated=polls_to_activate, canceled=polls_to_cancel, closed=polls_to_close
        )

    def _process_all_polls(self, *, dry_run: bool, now: datetime) -> tuple[int, int, int]:
        """Process all poll transitions and return counts.

        Args:
            dry_run: Whether this is a dry run.
            now: Current datetime.

        Returns:
            Tuple of (polls_activated, polls_canceled, polls_closed).
        """
        polls_to_activate = 0
        polls_to_cancel = 0
        polls_to_close = 0

        # Process DRAFT polls
        draft_polls = BookClubPoll.objects.filter(
            status=BookClubPoll.Status.DRAFT,
            poll_opens_at__lte=now,
        )
        for poll in draft_polls:
            if not poll.options.exists():
                polls_to_cancel += 1
                self._cancel_poll(poll, dry_run=dry_run, status_type="DRAFT")
            else:
                polls_to_activate += 1
                self._activate_poll(poll, dry_run=dry_run)

        # Process ACTIVE polls with no options
        active_polls = BookClubPoll.objects.filter(status=BookClubPoll.Status.ACTIVE)
        for poll in active_polls:
            if not poll.options.exists():
                polls_to_cancel += 1
                self._cancel_poll(poll, dry_run=dry_run, status_type="ACTIVE")

        # Process ACTIVE polls that should close
        active_polls_ready_to_close = BookClubPoll.objects.filter(
            status=BookClubPoll.Status.ACTIVE,
            poll_closes_at__lte=now,
        )
        for poll in active_polls_ready_to_close:
            polls_to_close += 1
            self._close_poll(poll, dry_run=dry_run)

        return polls_to_activate, polls_to_cancel, polls_to_close

    def _activate_poll(self, poll: BookClubPoll, *, dry_run: bool) -> None:
        """Activate a poll.

        Args:
            poll: The poll to activate.
            dry_run: Whether this is a dry run.
        """
        if not dry_run:
            poll.status = BookClubPoll.Status.ACTIVE
            poll.save(update_fields=["status"])

            # Notify all book club members that poll is open
            context = {"poll": poll, "book_club": poll.book_club}
            notify_book_club(
                poll.book_club,
                NotificationType.POLL_OPEN_FOR_VOTING,
                context,
            )

            # Schedule "closing soon" reminder for 2 hours before close
            reminder_time = poll.poll_closes_at - timedelta(hours=2)
            if reminder_time > timezone.now():
                schedule_notification(
                    NotificationType.POLL_CLOSING_SOON,
                    send_at=reminder_time,
                    book_club=poll.book_club,
                    context={"poll_id": str(poll.id), "book_club": poll.book_club},
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"{'Would activate' if dry_run else 'Activated'} poll {poll.id} for {poll.book_club.name}"
            )
        )

    def _cancel_poll(self, poll: BookClubPoll, *, dry_run: bool, status_type: str) -> None:
        """Cancel a poll.

        Args:
            poll: The poll to cancel.
            dry_run: Whether this is a dry run.
            status_type: The current status type (DRAFT or ACTIVE).
        """
        if not dry_run:
            poll.auto_cancel()
        self.stdout.write(
            self.style.WARNING(
                f"{'Would cancel' if dry_run else 'Canceled'} {status_type} poll {poll.id} "
                f"for {poll.book_club.name} (no options)"
            )
        )

    def _close_poll(self, poll: BookClubPoll, *, dry_run: bool) -> None:
        """Close a poll.

        Args:
            poll: The poll to close.
            dry_run: Whether this is a dry run.
        """
        if not dry_run:
            poll.status = BookClubPoll.Status.CLOSED
            poll.save(update_fields=["status"])

            # Notify all book club members that results are available
            context = {"poll": poll, "book_club": poll.book_club}
            notify_book_club(
                poll.book_club,
                NotificationType.POLL_RESULTS_AVAILABLE,
                context,
            )

        self.stdout.write(
            self.style.SUCCESS(f"{'Would close' if dry_run else 'Closed'} poll {poll.id} for {poll.book_club.name}")
        )

    def _print_summary(self, *, dry_run: bool, activated: int, canceled: int, closed: int) -> None:
        """Print summary of processed polls.

        Args:
            dry_run: Whether this is a dry run.
            activated: Number of polls activated.
            canceled: Number of polls canceled.
            closed: Number of polls closed.
        """
        total_processed = activated + canceled + closed

        if total_processed > 0:
            self.stdout.write(
                self.style.SUCCESS(
                    f"\n{'Would process' if dry_run else 'Processed'} {total_processed} poll(s): "
                    f"{activated} activated, {canceled} canceled, {closed} closed"
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("No polls require status transitions"))
