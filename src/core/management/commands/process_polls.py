"""Management command to process poll status transitions.

This command checks all polls and:
- Transitions DRAFT polls to ACTIVE (if they have options) or CANCELLED (if no options)
- Transitions ACTIVE polls to CLOSED when their end time has passed
- Sends push notifications for poll status changes

This can be run periodically via cron for proactive poll status management.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import BookClubPoll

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
        counts = BookClubPoll.objects.all().process_status_transitions(dry_run=dry_run, now=now)
        return counts["active"], counts["cancelled"], counts["closed"]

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
