"""Management command to process meeting proposal status transitions.

This command checks all meeting proposals and:
- Transitions OPEN proposals to CLOSED when their closes_at time has passed
- Sends push notifications for proposal status changes

This can be run periodically via cron for proactive proposal status management.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import MeetingProposal
from core.notifications import NotificationType, notify_book_club

if TYPE_CHECKING:
    from argparse import ArgumentParser


class Command(BaseCommand):
    """Django management command to process meeting proposal status transitions."""

    help = "Process meeting proposal status transitions (open→closed)"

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

        now = timezone.now()
        proposals_closed = self._process_proposals(dry_run=dry_run, now=now)

        self._print_summary(dry_run=dry_run, closed=proposals_closed)

    def _process_proposals(self, *, dry_run: bool, now: timezone.datetime) -> int:
        """Process all proposal transitions and return counts.

        Args:
            dry_run: Whether this is a dry run.
            now: Current datetime.

        Returns:
            Number of proposals closed.
        """
        proposals_closed = 0

        # Process OPEN proposals that should close
        proposals_to_close = MeetingProposal.objects.filter(
            status=MeetingProposal.Status.OPEN,
            closes_at__lte=now,
        ).select_related("book_club")

        for proposal in proposals_to_close:
            proposals_closed += 1
            self._close_proposal(proposal, dry_run=dry_run)

        return proposals_closed

    def _close_proposal(self, proposal: MeetingProposal, *, dry_run: bool) -> None:
        """Close a proposal.

        Args:
            proposal: The proposal to close.
            dry_run: Whether this is a dry run.
        """
        if not dry_run:
            proposal.status = MeetingProposal.Status.CLOSED
            proposal.save(update_fields=["status"])

            # Notify all book club members that availability collection has closed
            context = {"proposal": proposal, "book_club": proposal.book_club}
            notify_book_club(
                proposal.book_club,
                NotificationType.MEETING_PROPOSAL_CLOSED,
                context,
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"{'Would close' if dry_run else 'Closed'} proposal {proposal.id} for {proposal.book_club.name}"
            )
        )

    def _print_summary(self, *, dry_run: bool, closed: int) -> None:
        """Print summary of processed proposals.

        Args:
            dry_run: Whether this is a dry run.
            closed: Number of proposals closed.
        """
        if closed > 0:
            action = "Would process" if dry_run else "Processed"
            self.stdout.write(self.style.SUCCESS(f"\n{action} {closed} proposal(s): {closed} closed"))
        else:
            self.stdout.write(self.style.SUCCESS("No proposals require status transitions"))
