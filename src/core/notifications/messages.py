"""Message templates for each notification type."""

from __future__ import annotations

import zoneinfo
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.urls import reverse
from django.utils import timezone

from core.notifications.types import NotificationType

if TYPE_CHECKING:
    from core.models import Book, BookClub, BookClubPoll, Meeting, MeetingProposal, MeetingRSVP, User, UserSticker


def _format_time_remaining(end_time: datetime) -> str:
    """Format time remaining until end_time as a human-readable string.

    Args:
        end_time: The datetime when the event ends.

    Returns:
        Human-readable string like "1 hour 34 minutes" or "45 minutes".
    """
    remaining = end_time - timezone.now()

    # Handle edge cases
    if remaining <= timedelta(0):
        return "less than a minute"

    total_minutes = int(remaining.total_seconds() // 60)
    hours = total_minutes // 60
    minutes = total_minutes % 60

    parts = []
    if hours > 0:
        parts.append(f"{hours} hour" if hours == 1 else f"{hours} hours")
    if minutes > 0:
        parts.append(f"{minutes} minute" if minutes == 1 else f"{minutes} minutes")

    return " ".join(parts) if parts else "less than a minute"


# ``ruff format`` rewrites a parenthesized multi-exception ``except`` clause into the
# Python 2 ``except A, B:`` form, which is a SyntaxError. Naming the tuple avoids it.
_TIMEZONE_LOOKUP_ERRORS = (KeyError, ValueError)


def _resolve_timezone(tz_name: str) -> zoneinfo.ZoneInfo:
    """Resolve an IANA timezone name, falling back to UTC when it is unknown or invalid.

    Args:
        tz_name: IANA timezone name (e.g., 'America/Los_Angeles').

    Returns:
        The matching ZoneInfo, or UTC if tz_name cannot be resolved.
    """
    try:
        return zoneinfo.ZoneInfo(tz_name)
    except _TIMEZONE_LOOKUP_ERRORS:
        return zoneinfo.ZoneInfo("UTC")


def _format_meeting_time_with_tz(meeting_at: datetime, tz_name: str) -> str:
    """Format meeting time in the scheduler's timezone with abbreviation.

    Args:
        meeting_at: The UTC datetime of the meeting.
        tz_name: IANA timezone name (e.g., 'America/Los_Angeles').

    Returns:
        Formatted time string like "8:00 PM PST".
    """
    tz = _resolve_timezone(tz_name)

    local_dt = meeting_at.astimezone(tz)
    tz_abbrev = local_dt.strftime("%Z")
    return f"{local_dt.strftime('%I:%M %p').lstrip('0')} {tz_abbrev}"


def _get_meeting_day_label(meeting_at: datetime, tz_name: str) -> str:
    """Determine whether the meeting is 'Today' or 'Tomorrow' relative to the meeting's timezone.

    Args:
        meeting_at: The UTC datetime of the meeting.
        tz_name: IANA timezone name (e.g., 'America/Los_Angeles').

    Returns:
        'Today' if the meeting is on the current date, otherwise 'Tomorrow'.
    """
    tz = _resolve_timezone(tz_name)

    local_meeting = meeting_at.astimezone(tz)
    local_now = timezone.now().astimezone(tz)

    if local_meeting.date() == local_now.date():
        return "Today"
    return "Tomorrow"


def _format_meeting_date_with_tz(meeting_at: datetime, tz_name: str) -> str:
    """Format meeting date and time in the scheduler's timezone with abbreviation.

    Args:
        meeting_at: The UTC datetime of the meeting.
        tz_name: IANA timezone name (e.g., 'America/Los_Angeles').

    Returns:
        Formatted date string like "January 15 at 8:00 PM PST".
    """
    tz = _resolve_timezone(tz_name)

    local_dt = meeting_at.astimezone(tz)
    tz_abbrev = local_dt.strftime("%Z")
    time_str = local_dt.strftime("%I:%M %p").lstrip("0")
    return f"{local_dt.strftime('%B %d')} at {time_str} {tz_abbrev}"


@dataclass
class NotificationMessage:
    """A notification message with title, body, and optional URL."""

    title: str
    body: str
    url: str | None = None


def get_message(notification_type: NotificationType, context: dict[str, Any]) -> NotificationMessage:
    """Generate notification message from type and context.

    Args:
        notification_type: The type of notification.
        context: Dict containing contextual data (book_club, poll, user, etc.).

    Returns:
        NotificationMessage with formatted title, body, and URL.
    """
    generators = {
        NotificationType.POLL_SUGGESTOR_SELECTED: _poll_suggestor_selected,
        NotificationType.POLL_SUGGESTION_CLOSING_SOON: _poll_suggestion_closing_soon,
        NotificationType.POLL_OPEN_FOR_VOTING: _poll_open_for_voting,
        NotificationType.POLL_CLOSING_SOON: _poll_closing_soon,
        NotificationType.POLL_RESULTS_AVAILABLE: _poll_results_available,
        NotificationType.MEETING_PROPOSAL_OPEN: _meeting_proposal_open,
        NotificationType.MEETING_PROPOSAL_CLOSING_SOON: _meeting_proposal_closing_soon,
        NotificationType.MEETING_PROPOSAL_CLOSED: _meeting_proposal_closed,
        NotificationType.MEETING_SCHEDULED: _meeting_scheduled,
        NotificationType.MEETING_REMINDER: _meeting_reminder,
        NotificationType.RATE_BOOK_BEFORE_MEETING: _rate_book_before_meeting,
        NotificationType.RATE_PLACE_AFTER_MEETING: _rate_place_after_meeting,
        NotificationType.PROMISED_BOOK_NOT_RATED: _promised_book_not_rated,
        NotificationType.MEETING_EDITED: _meeting_edited,
        NotificationType.MEETING_DELETED: _meeting_deleted,
        NotificationType.MEETING_RSVP: _meeting_rsvp,
        NotificationType.NEW_CURRENT_BOOK: _new_current_book,
        NotificationType.MEMBER_ADDED: _member_added,
        NotificationType.MEMBER_ADDED_BY_ADMIN: _member_added_by_admin,
        NotificationType.MEMBER_ADDED_ANNOUNCEMENT: _member_added_announcement,
        NotificationType.MEMBER_REMOVED: _member_removed,
        NotificationType.ROLE_PROMOTED_TO_MANAGER: _role_promoted_to_manager,
        NotificationType.ROLE_PROMOTED_TO_ADMIN: _role_promoted_to_admin,
        NotificationType.ROLE_DEMOTED_FROM_MANAGER: _role_demoted_from_manager,
        NotificationType.ROLE_DEMOTED_FROM_ADMIN: _role_demoted_from_admin,
        NotificationType.STANDING_CHANGED_TO_BAD: _standing_changed_to_bad,
        NotificationType.STANDING_CHANGED_TO_GOOD: _standing_changed_to_good,
        NotificationType.STICKER_AWARDED: _sticker_awarded,
    }
    return generators[notification_type](context)


# Poll notifications


def _poll_suggestor_selected(context: dict[str, Any]) -> NotificationMessage:
    """You've been selected to suggest a book."""
    poll: BookClubPoll = context["poll"]
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Suggest a Book - {book_club.name}",
        body="You've been selected to suggest a book for the upcoming poll!",
        url=f"/book-clubs/{book_club.id}/polls/{poll.id}/",
    )


def _poll_suggestion_closing_soon(context: dict[str, Any]) -> NotificationMessage:
    """Reminder: suggestion window is closing soon and you haven't suggested."""
    poll: BookClubPoll = context["poll"]
    book_club: BookClub = context["book_club"]
    title = poll.title or "Book Poll"
    time_remaining = _format_time_remaining(poll.poll_opens_at)
    return NotificationMessage(
        title=f"Suggest Soon - {book_club.name}",
        body=f'"{title}" suggestions close in {time_remaining}. Add your suggestion!',
        url=f"/book-clubs/{book_club.id}/polls/{poll.id}/",
    )


def _poll_open_for_voting(context: dict[str, Any]) -> NotificationMessage:
    """A poll is now open for voting."""
    poll: BookClubPoll = context["poll"]
    book_club: BookClub = context["book_club"]
    title = poll.title or "Book Poll"
    return NotificationMessage(
        title=f"Vote Now - {book_club.name}",
        body=f'"{title}" is open for voting. Cast your vote!',
        url=f"/book-clubs/{book_club.id}/polls/{poll.id}/",
    )


def _poll_closing_soon(context: dict[str, Any]) -> NotificationMessage:
    """Reminder: poll is closing soon and you haven't voted."""
    poll: BookClubPoll = context["poll"]
    book_club: BookClub = context["book_club"]
    title = poll.title or "Book Poll"
    time_remaining = _format_time_remaining(poll.poll_closes_at)
    return NotificationMessage(
        title=f"Vote Soon - {book_club.name}",
        body=f'"{title}" closes in {time_remaining}. Don\'t forget to vote!',
        url=f"/book-clubs/{book_club.id}/polls/{poll.id}/",
    )


def _poll_results_available(context: dict[str, Any]) -> NotificationMessage:
    """Poll results are now available."""
    poll: BookClubPoll = context["poll"]
    book_club: BookClub = context["book_club"]
    title = poll.title or "Book Poll"
    return NotificationMessage(
        title=f"Poll Results - {book_club.name}",
        body=f'"{title}" has ended. See the results!',
        url=f"/book-clubs/{book_club.id}/polls/{poll.id}/",
    )


# Meeting notifications


def _meeting_proposal_open(context: dict[str, Any]) -> NotificationMessage:
    """A meeting proposal is open for responses."""
    proposal: MeetingProposal = context["proposal"]
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Schedule Meeting - {book_club.name}",
        body=f'"{proposal.title}" - Share your availability!',
        url=f"/book-clubs/{book_club.id}/meetings/proposals/{proposal.id}/",
    )


def _meeting_proposal_closing_soon(context: dict[str, Any]) -> NotificationMessage:
    """Reminder: meeting proposal is closing soon."""
    proposal: MeetingProposal = context["proposal"]
    book_club: BookClub = context["book_club"]
    time_remaining = _format_time_remaining(proposal.closes_at)
    return NotificationMessage(
        title=f"Respond Soon - {book_club.name}",
        body=f'"{proposal.title}" closes in {time_remaining}. Share your availability!',
        url=f"/book-clubs/{book_club.id}/meetings/proposals/{proposal.id}/",
    )


def _meeting_proposal_closed(context: dict[str, Any]) -> NotificationMessage:
    """Meeting proposal availability has closed."""
    proposal: MeetingProposal = context["proposal"]
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Availability Closed - {book_club.name}",
        body=f'"{proposal.title}" availability has closed. Check back for the scheduled meeting!',
        url=f"/book-clubs/{book_club.id}/meetings/proposals/{proposal.id}/",
    )


def _meeting_scheduled(context: dict[str, Any]) -> NotificationMessage:
    """A meeting has been scheduled."""
    meeting: Meeting = context["meeting"]
    book_club: BookClub = context["book_club"]
    meeting_date = _format_meeting_date_with_tz(meeting.meeting_at, meeting.timezone)
    return NotificationMessage(
        title=f"Meeting Scheduled - {book_club.name}",
        body=f"Meeting scheduled for {meeting_date}",
        url=f"/book-clubs/{book_club.id}/meetings/",
    )


def _meeting_reminder(context: dict[str, Any]) -> NotificationMessage:
    """Reminder: meeting is today or tomorrow."""
    meeting: Meeting = context["meeting"]
    book_club: BookClub = context["book_club"]
    meeting_time = _format_meeting_time_with_tz(meeting.meeting_at, meeting.timezone)
    day_label = _get_meeting_day_label(meeting.meeting_at, meeting.timezone)
    return NotificationMessage(
        title=f"Meeting {day_label} - {book_club.name}",
        body=f"Reminder: Your book club meets {day_label.lower()} at {meeting_time}",
        url=f"/book-clubs/{book_club.id}/meetings/",
    )


def _rate_book_before_meeting(context: dict[str, Any]) -> NotificationMessage:
    """Reminder: rate the book before the upcoming meeting."""
    meeting: Meeting = context["meeting"]
    book_club: BookClub = context["book_club"]
    book: Book = meeting.book
    meeting_time = _format_meeting_time_with_tz(meeting.meeting_at, meeting.timezone)
    day_label = _get_meeting_day_label(meeting.meeting_at, meeting.timezone)
    return NotificationMessage(
        title=f"Rate {book.title} - {book_club.name}",
        body=f"Don't forget to rate the book before {day_label.lower()}'s meeting at {meeting_time}",
        url=f"/book-clubs/{book_club.id}/books/{book.id}/",
    )


def _promised_book_not_rated(context: dict[str, Any]) -> NotificationMessage:
    """Reminder: you promised to finish the book, and the meeting has passed without your rating."""
    meeting: Meeting = context["meeting"]
    book_club: BookClub = context["book_club"]
    book: Book = meeting.book
    return NotificationMessage(
        title=f"Rate {book.title} - {book_club.name}",
        body=f"You promised to finish {book.title}. Rate it when you're done so the club can see you kept your promise",
        url=f"/book-clubs/{book_club.id}/books/{book.id}/",
    )


def _rate_place_after_meeting(context: dict[str, Any]) -> NotificationMessage:
    """Nudge: rate where yesterday's meeting was held."""
    meeting: Meeting = context["meeting"]
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"How was {meeting.meeting_location}? - {book_club.name}",
        body=f"Rate where you met for {meeting.book.title} so the club can see which places work.",
        url=f"/book-clubs/{book_club.id}/meetings/{meeting.id}/?rate=1#place-rating",
    )


def _meeting_edited(context: dict[str, Any]) -> NotificationMessage:
    """A meeting has been updated."""
    meeting: Meeting = context["meeting"]
    book_club: BookClub = context["book_club"]
    meeting_date = _format_meeting_date_with_tz(meeting.meeting_at, meeting.timezone)
    return NotificationMessage(
        title=f"Meeting Updated - {book_club.name}",
        body=f"The meeting on {meeting_date} has been updated. Check the details!",
        url=f"/book-clubs/{book_club.id}/#meetings",
    )


def _meeting_deleted(context: dict[str, Any]) -> NotificationMessage:
    """A meeting has been cancelled."""
    book_club: BookClub = context["book_club"]
    book_title: str = context["book_title"]
    meeting_date = _format_meeting_date_with_tz(context["meeting_at"], context["meeting_timezone"])
    return NotificationMessage(
        title=f"Meeting Cancelled - {book_club.name}",
        body=f"The meeting for {book_title} scheduled for {meeting_date} has been cancelled.",
        url=f"/book-clubs/{book_club.id}/",
    )


# Book club events


def _new_current_book(context: dict[str, Any]) -> NotificationMessage:
    """A new current book has been set."""
    book: Book = context["book"]
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"New Book - {book_club.name}",
        body=f'Now reading: "{book.title}"',
        url=f"/book-clubs/{book_club.id}/",
    )


# Membership events


def _member_added(context: dict[str, Any]) -> NotificationMessage:
    """Welcome message to the new member."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Welcome to {book_club.name}!",
        body="You've joined the book club. Check out what's happening!",
        url=f"/book-clubs/{book_club.id}/",
    )


def _member_added_by_admin(context: dict[str, Any]) -> NotificationMessage:
    """Welcome message when added by an admin."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Welcome to {book_club.name}!",
        body="You've been added to this book club. Check out what's happening!",
        url=f"/book-clubs/{book_club.id}/",
    )


def _member_added_announcement(context: dict[str, Any]) -> NotificationMessage:
    """Announce new member to the club."""
    book_club: BookClub = context["book_club"]
    new_member: User = context["new_member"]
    display_name = new_member.get_full_name() or new_member.username
    return NotificationMessage(
        title=f"New Member - {book_club.name}",
        body=f"{display_name} has joined the book club!",
        url=f"/book-clubs/{book_club.id}/members/",
    )


def _member_removed(context: dict[str, Any]) -> NotificationMessage:
    """Notify removed member."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Removed from {book_club.name}",
        body="You have been removed from the book club.",
        url=None,
    )


# Role changes


def _role_promoted_to_manager(context: dict[str, Any]) -> NotificationMessage:
    """Notify user they've been promoted to manager."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Promoted - {book_club.name}",
        body="You've been promoted to Manager! You can now manage polls and meetings.",
        url=f"/book-clubs/{book_club.id}/",
    )


def _role_promoted_to_admin(context: dict[str, Any]) -> NotificationMessage:
    """Notify user they've been promoted to admin."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Promoted - {book_club.name}",
        body="You've been promoted to Admin! You now have full control over the book club.",
        url=f"/book-clubs/{book_club.id}/config/",
    )


def _role_demoted_from_manager(context: dict[str, Any]) -> NotificationMessage:
    """Notify user they've been demoted from manager."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Role Changed - {book_club.name}",
        body="You are no longer a Manager.",
        url=f"/book-clubs/{book_club.id}/",
    )


def _role_demoted_from_admin(context: dict[str, Any]) -> NotificationMessage:
    """Notify user they've been demoted from admin."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Role Changed - {book_club.name}",
        body="You are no longer an Admin.",
        url=f"/book-clubs/{book_club.id}/",
    )


# Standing changes


def _standing_changed_to_bad(context: dict[str, Any]) -> NotificationMessage:
    """Notify user their standing changed to bad."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Standing Changed - {book_club.name}",
        body="Your standing in the book club has been changed to Bad.",
        url=f"/book-clubs/{book_club.id}/",
    )


def _standing_changed_to_good(context: dict[str, Any]) -> NotificationMessage:
    """Notify user their standing changed to good."""
    book_club: BookClub = context["book_club"]
    return NotificationMessage(
        title=f"Standing Restored - {book_club.name}",
        body="Your standing in the book club has been restored to Good.",
        url=f"/book-clubs/{book_club.id}/",
    )


# Sticker notifications


_RSVP_PHRASES = {
    "going": ("is going to", "is now going to"),
    "maybe": ("might come to", "now might come to"),
    "not_going": ("can't make it to", "now can't make it to"),
}


def _meeting_rsvp(context: dict[str, Any]) -> NotificationMessage:
    """Tell a meeting's organizer that a member answered, or changed their answer."""
    rsvp: MeetingRSVP = context["rsvp"]
    meeting: Meeting = context["meeting"]
    book_club: BookClub = context["book_club"]
    first_answer, changed_answer = _RSVP_PHRASES[rsvp.response]
    phrase = changed_answer if context.get("changed") else first_answer
    meeting_date = _format_meeting_date_with_tz(meeting.meeting_at, meeting.timezone)
    return NotificationMessage(
        title=f"RSVP - {book_club.name}",
        body=f"{rsvp.user.display_name} {phrase} the meeting on {meeting_date}.",
        url=f"/book-clubs/{book_club.id}/#meetings",
    )


def _sticker_awarded(context: dict[str, Any]) -> NotificationMessage:
    """Tell a member they earned a sticker."""
    sticker: UserSticker = context["sticker"]
    book_club: BookClub = context["book_club"]
    user: User = context["user"]
    definition = sticker.definition
    if sticker.book is not None:
        body = f'You earned the {definition.name} sticker for "{sticker.book.title}"!'
    else:
        body = f"You earned the {definition.name} sticker! {definition.description}."
    return NotificationMessage(
        title=f"New Sticker - {book_club.name}",
        body=body,
        url=reverse("public_profile", args=[user.username]),
    )
