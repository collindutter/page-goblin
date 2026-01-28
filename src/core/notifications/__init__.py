"""Push notification infrastructure.

This module provides a simple API for sending push notifications when events happen.

Usage:
    from core.notifications import notify_user, notify_book_club, NotificationType

    # Notify a single user
    notify_user(user, NotificationType.POLL_SUGGESTOR_SELECTED, {"poll": poll, "book_club": book_club})

    # Notify all book club members (except specified users)
    notify_book_club(book_club, NotificationType.POLL_OPEN_FOR_VOTING, {"poll": poll}, exclude_users=[request.user])

    # Schedule a future notification
    from core.notifications import schedule_notification
    schedule_notification(
        NotificationType.MEETING_REMINDER,
        send_at=meeting_time - timedelta(days=1),
        book_club=book_club,
        context={"meeting_id": str(meeting.id)},
    )
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from core.notifications.messages import get_message
from core.notifications.models import ScheduledNotification
from core.notifications.sender import send_notification
from core.notifications.types import NotificationType

if TYPE_CHECKING:
    from datetime import datetime

    from core.models import BookClub, User

__all__ = [
    "NotificationType",
    "notify_book_club",
    "notify_user",
    "schedule_notification",
]


def notify_user(
    user: User,
    notification_type: NotificationType,
    context: dict[str, Any],
) -> bool:
    """Send a notification to a single user.

    Args:
        user: The user to notify.
        notification_type: The type of notification event.
        context: Dict containing contextual data for message generation.

    Returns:
        True if notification was sent successfully.

    Example:
        notify_user(
            user=selected_user,
            notification_type=NotificationType.POLL_SUGGESTOR_SELECTED,
            context={"poll": poll, "book_club": book_club},
        )
    """
    message = get_message(notification_type, context)
    return send_notification(user, message.title, message.body, message.url)


def notify_book_club(
    book_club: BookClub,
    notification_type: NotificationType,
    context: dict[str, Any],
    *,
    exclude_users: list[User] | None = None,
) -> int:
    """Send a notification to all members of a book club.

    Args:
        book_club: The book club whose members to notify.
        notification_type: The type of notification event.
        context: Dict containing contextual data for message generation.
        exclude_users: Optional list of users to exclude (e.g., the action performer).

    Returns:
        Number of notifications successfully sent.

    Example:
        notify_book_club(
            book_club=book_club,
            notification_type=NotificationType.POLL_OPEN_FOR_VOTING,
            context={"poll": poll, "book_club": book_club},
            exclude_users=[request.user],
        )
    """
    message = get_message(notification_type, context)
    exclude_ids = {u.id for u in (exclude_users or [])}

    members = book_club.members.exclude(id__in=exclude_ids)
    sent_count = 0
    for member in members:
        if send_notification(member, message.title, message.body, message.url):
            sent_count += 1
    return sent_count


def schedule_notification(
    notification_type: NotificationType,
    send_at: datetime,
    book_club: BookClub,
    context: dict[str, Any],
    *,
    user: User | None = None,
) -> ScheduledNotification:
    """Schedule a notification for future delivery.

    Args:
        notification_type: The type of notification event.
        send_at: When to send the notification.
        book_club: The book club context (also used for bulk notifications if user is None).
        context: Dict containing contextual data. Must be JSON-serializable (use string IDs).
        user: Specific user to notify. If None, notifies all book club members.

    Returns:
        The created ScheduledNotification instance.

    Example:
        schedule_notification(
            NotificationType.MEETING_REMINDER,
            send_at=meeting.meeting_at - timedelta(days=1),
            book_club=book_club,
            context={"meeting_id": str(meeting.id)},
        )
    """
    return ScheduledNotification.objects.create(
        notification_type=notification_type.value,
        send_at=send_at,
        book_club=book_club,
        user=user,
        context_json=context,
    )
