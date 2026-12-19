"""Notification type definitions."""

from enum import StrEnum


class NotificationType(StrEnum):
    """All notification event types in the system."""

    # Poll events
    POLL_SUGGESTOR_SELECTED = "poll_suggestor_selected"
    POLL_SUGGESTION_CLOSING_SOON = "poll_suggestion_closing_soon"
    POLL_OPEN_FOR_VOTING = "poll_open_for_voting"
    POLL_CLOSING_SOON = "poll_closing_soon"
    POLL_RESULTS_AVAILABLE = "poll_results_available"

    # Meeting events
    MEETING_PROPOSAL_OPEN = "meeting_proposal_open"
    MEETING_PROPOSAL_CLOSING_SOON = "meeting_proposal_closing_soon"
    MEETING_PROPOSAL_CLOSED = "meeting_proposal_closed"
    MEETING_SCHEDULED = "meeting_scheduled"
    MEETING_REMINDER = "meeting_reminder"
    RATE_BOOK_BEFORE_MEETING = "rate_book_before_meeting"
    RATE_PLACE_AFTER_MEETING = "rate_place_after_meeting"
    PROMISED_BOOK_NOT_RATED = "promised_book_not_rated"
    MEETING_EDITED = "meeting_edited"
    MEETING_DELETED = "meeting_deleted"
    MEETING_RSVP = "meeting_rsvp"

    # Book club events
    NEW_CURRENT_BOOK = "new_current_book"

    # Membership events
    MEMBER_ADDED = "member_added"
    MEMBER_ADDED_BY_ADMIN = "member_added_by_admin"
    MEMBER_ADDED_ANNOUNCEMENT = "member_added_announcement"
    MEMBER_REMOVED = "member_removed"
    ROLE_PROMOTED_TO_MANAGER = "role_promoted_to_manager"
    ROLE_PROMOTED_TO_ADMIN = "role_promoted_to_admin"
    ROLE_DEMOTED_FROM_MANAGER = "role_demoted_from_manager"
    ROLE_DEMOTED_FROM_ADMIN = "role_demoted_from_admin"
    STANDING_CHANGED_TO_BAD = "standing_changed_to_bad"
    STANDING_CHANGED_TO_GOOD = "standing_changed_to_good"

    # Sticker events
    STICKER_AWARDED = "sticker_awarded"
