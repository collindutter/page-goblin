"""Management command to process reminder notifications.

This command checks for events that need reminder notifications:
- Poll suggestion windows closing within 2 hours (notify eligible suggesters who haven't suggested)
- Polls closing within 2 hours (notify eligible voters who haven't voted, including members who can vote by
  promising to finish the current book)
- Meeting proposals closing within 2 hours (notify non-responders)
- Meetings occurring within 1 day (notify all members)
- The morning after a meeting (ask members who haven't rated where it was held)
- A day after a meeting, members who promised to finish its book and still haven't rated it

Uses SentReminderRecord to track which users have been notified,
preventing duplicate notifications even if end times change.

This should be run periodically (every minute) via the scheduler.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand
from django.db.models import Exists, OuterRef
from django.utils import timezone

from core.models import (
    BookClubConfiguration,
    BookClubPoll,
    BookClubRating,
    CurrentBookPromise,
    Meeting,
    MeetingPlaceRating,
    MeetingProposal,
    MeetingRSVP,
)
from core.notifications import NotificationType, notify_user
from core.notifications.models import SentReminderRecord

if TYPE_CHECKING:
    from argparse import ArgumentParser


@dataclass
class ReminderCounts:
    """Counts of reminders sent by type."""

    suggestion: int = 0
    poll: int = 0
    proposal: int = 0
    meeting: int = 0
    rate_book: int = 0
    rate_place: int = 0
    promise: int = 0

    @property
    def total(self) -> int:
        """Return total reminders sent."""
        return (
            self.suggestion + self.poll + self.proposal + self.meeting + self.rate_book + self.rate_place + self.promise
        )


# Notification windows
SUGGESTION_REMINDER_WINDOW = timedelta(hours=2)
POLL_REMINDER_WINDOW = timedelta(hours=2)
PROPOSAL_REMINDER_WINDOW = timedelta(hours=2)
MEETING_REMINDER_WINDOW = timedelta(days=1)
# How long after its send time a rate-the-place reminder can still go out (covers scheduler gaps,
# and keeps a first deploy from nudging members about old meetings).
RATE_PLACE_REMINDER_GRACE = timedelta(days=2)
# Members who promised to finish a book hear about it this long after the meeting, and no later than the cutoff,
# so a deploy doesn't remind anyone about a meeting long past
PROMISE_REMINDER_DELAY = timedelta(days=1)
PROMISE_REMINDER_CUTOFF = timedelta(days=7)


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

        counts = ReminderCounts(
            suggestion=self._process_suggestion_reminders(dry_run=dry_run),
            poll=self._process_poll_reminders(dry_run=dry_run),
            proposal=self._process_proposal_reminders(dry_run=dry_run),
            meeting=self._process_meeting_reminders(dry_run=dry_run),
            rate_book=self._process_rate_book_reminders(dry_run=dry_run),
            rate_place=self._process_rate_place_reminders(dry_run=dry_run),
            promise=self._process_promise_reminders(dry_run=dry_run),
        )

        self._print_summary(dry_run=dry_run, counts=counts)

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
                result = notify_user(member, NotificationType.POLL_SUGGESTION_CLOSING_SOON, context)
                SentReminderRecord.objects.record_sent(poll, "suggestion_closing_soon", member)
                if result:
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
                # Remind members who can vote, including those who can vote by promising to finish the current book
                can_vote, _ = poll.book_club.can_user_vote(member)
                if not can_vote and not poll.book_club.can_user_vote_with_promise(member):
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
                result = notify_user(member, NotificationType.POLL_CLOSING_SOON, context)
                SentReminderRecord.objects.record_sent(poll, "poll_closing_soon", member)
                if result:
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
                result = notify_user(member, NotificationType.MEETING_PROPOSAL_CLOSING_SOON, context)
                SentReminderRecord.objects.record_sent(proposal, "proposal_closing_soon", member)
                if result:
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
                result = notify_user(member, NotificationType.MEETING_REMINDER, context)
                SentReminderRecord.objects.record_sent(meeting, "meeting_reminder", member)
                if result:
                    sent_count += 1
                    self.stdout.write(f"Sent MEETING_REMINDER to {member.username} for meeting {meeting.id}")

        return sent_count

    def _process_rate_book_reminders(self, *, dry_run: bool) -> int:
        """Send RATE_BOOK_BEFORE_MEETING to members who haven't rated the book yet.

        Uses the same window as meeting reminders (1 day before meeting).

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
            book_club = meeting.book_club
            book = meeting.book

            # Get members who have already rated this book
            members_who_rated = BookClubRating.objects.filter(
                book_club=book_club,
                book=book,
            ).values_list("rated_by_user_id", flat=True)

            # Get members who haven't rated
            members_to_notify = book_club.members.exclude(id__in=members_who_rated)

            for member in members_to_notify:
                # Check if already notified
                if SentReminderRecord.objects.has_been_sent(meeting, "rate_book_before_meeting", member):
                    continue

                if dry_run:
                    self.stdout.write(
                        f"Would send RATE_BOOK_BEFORE_MEETING to {member.username} for meeting {meeting.id}"
                    )
                    sent_count += 1
                    continue

                # Send notification
                context = {"meeting": meeting, "book_club": book_club}
                result = notify_user(member, NotificationType.RATE_BOOK_BEFORE_MEETING, context)
                SentReminderRecord.objects.record_sent(meeting, "rate_book_before_meeting", member)
                if result:
                    sent_count += 1
                    self.stdout.write(f"Sent RATE_BOOK_BEFORE_MEETING to {member.username} for meeting {meeting.id}")

        return sent_count

    def _process_rate_place_reminders(self, *, dry_run: bool) -> int:
        """Send RATE_PLACE_AFTER_MEETING the morning after a meeting to members who haven't rated its place.

        Goes out from ``Meeting.rate_place_reminder_at`` (10 AM the next day, meeting's timezone) for up to
        ``RATE_PLACE_REMINDER_GRACE``. Skips meetings with no location, members who said they couldn't go and members who turned the
        reminder off in Notification Settings.

        Args:
            dry_run: Whether this is a dry run.

        Returns:
            Number of notifications sent.
        """
        now = timezone.now()
        # The send time is at most ~2 days after the meeting (next local morning), so this bounds the scan.
        meetings = (
            Meeting.objects.filter(
                meeting_at__lt=now,
                meeting_at__gte=now - RATE_PLACE_REMINDER_GRACE - timedelta(days=2),
            )
            .exclude(meeting_location="")
            .select_related("book_club", "book")
        )

        sent_count = 0
        for meeting in meetings:
            send_at = meeting.rate_place_reminder_at
            if not (send_at <= now < send_at + RATE_PLACE_REMINDER_GRACE) or not meeting.can_rate_place:
                continue

            book_club = meeting.book_club
            already_rated = MeetingPlaceRating.objects.filter(meeting=meeting).values_list("user_id", flat=True)
            not_going = MeetingRSVP.objects.filter(
                meeting=meeting, response=MeetingRSVP.Response.NOT_GOING
            ).values_list("user_id", flat=True)
            members_to_notify = (
                book_club.members.filter(notify_rate_place=True).exclude(id__in=already_rated).exclude(id__in=not_going)
            )

            for member in members_to_notify:
                if SentReminderRecord.objects.has_been_sent(meeting, "rate_place_after_meeting", member):
                    continue

                if dry_run:
                    self.stdout.write(
                        f"Would send RATE_PLACE_AFTER_MEETING to {member.username} for meeting {meeting.id}"
                    )
                    sent_count += 1
                    continue

                context = {"meeting": meeting, "book_club": book_club}
                result = notify_user(member, NotificationType.RATE_PLACE_AFTER_MEETING, context)
                SentReminderRecord.objects.record_sent(meeting, "rate_place_after_meeting", member)
                if result:
                    sent_count += 1
                    self.stdout.write(f"Sent RATE_PLACE_AFTER_MEETING to {member.username} for meeting {meeting.id}")

        return sent_count

    def _process_promise_reminders(self, *, dry_run: bool) -> int:
        """Send PROMISED_BOOK_NOT_RATED to members who promised to finish a meeting's book and haven't rated it.

        Members can vote or suggest before rating the current book by promising to finish it. A day after
        the meeting, anyone whose promise is still open gets one nudge. Meetings more than a week past are left
        alone.

        Args:
            dry_run: Whether this is a dry run.

        Returns:
            Number of notifications sent.
        """
        now = timezone.now()
        meetings = Meeting.objects.filter(
            meeting_at__lte=now - PROMISE_REMINDER_DELAY,
            meeting_at__gt=now - PROMISE_REMINDER_CUTOFF,
        ).select_related("book_club", "book")

        sent_count = 0
        for meeting in meetings:
            book_club = meeting.book_club
            # A progress-only row with no rating doesn't keep the promise
            rated = BookClubRating.objects.filter(
                book_club=book_club, book=meeting.book, rated_by_user=OuterRef("user"), rating__isnull=False
            )
            promises = (
                CurrentBookPromise.objects.filter(
                    book_club=book_club, book=meeting.book, user__in=book_club.members.all()
                )
                .exclude(Exists(rated))
                .select_related("user")
            )

            for promise in promises:
                member = promise.user
                if SentReminderRecord.objects.has_been_sent(meeting, "promised_book_not_rated", member):
                    continue

                if dry_run:
                    self.stdout.write(
                        f"Would send PROMISED_BOOK_NOT_RATED to {member.username} for meeting {meeting.id}"
                    )
                    sent_count += 1
                    continue

                context = {"meeting": meeting, "book_club": book_club}
                result = notify_user(member, NotificationType.PROMISED_BOOK_NOT_RATED, context)
                SentReminderRecord.objects.record_sent(meeting, "promised_book_not_rated", member)
                if result:
                    sent_count += 1
                    self.stdout.write(f"Sent PROMISED_BOOK_NOT_RATED to {member.username} for meeting {meeting.id}")

        return sent_count

    def _print_summary(self, *, dry_run: bool, counts: ReminderCounts) -> None:
        """Print summary of processed reminders.

        Args:
            dry_run: Whether this is a dry run.
            counts: Counts of reminders sent by type.
        """
        if counts.total > 0:
            action = "Would send" if dry_run else "Sent"
            self.stdout.write(
                self.style.SUCCESS(
                    f"\n{action} {counts.total} reminder(s): "
                    f"{counts.suggestion} suggestion closing, {counts.poll} poll closing, "
                    f"{counts.proposal} proposal closing, {counts.meeting} meeting, {counts.rate_book} rate book, "
                    f"{counts.rate_place} rate place, {counts.promise} promise"
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("No reminders to send"))
