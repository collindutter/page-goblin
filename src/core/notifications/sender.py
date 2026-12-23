"""Low-level push notification sender."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from webpush.models import PushInformation
from webpush.utils import send_to_subscription

from core.notifications.subscriptions import push_subscriptions_for

if TYPE_CHECKING:
    from core.models import User

logger = logging.getLogger(__name__)
canonical_logger = logging.getLogger("core.notifications")


@dataclass
class NotificationLogContext:
    """Context for canonical notification log lines."""

    notification_type: str
    book_club_id: str | None = None
    book_club_name: str | None = None
    poll_id: str | None = None
    meeting_id: str | None = None
    proposal_id: str | None = None
    source: str = "direct"


def _format_logfmt(data: dict[str, str | float | None]) -> str:
    """Format key=value pairs as logfmt string."""
    parts = []
    for key, value in data.items():
        if value is None:
            continue
        if isinstance(value, str) and (" " in value or '"' in value or "=" in value):
            # Quote strings with special characters, escape inner quotes
            escaped = str(value).replace('"', '\\"')
            formatted = f'"{escaped}"'
        else:
            formatted = value
        parts.append(f"{key}={formatted}")
    return " ".join(parts)


def _emit_canonical_log(
    *,
    status: str,
    duration_ms: float,
    user: User,
    log_context: NotificationLogContext | None,
    error_info: dict[str, str] | None = None,
) -> None:
    """Emit a canonical log line for a notification send attempt."""
    log_data: dict[str, str | float | None] = {
        "status": status,
        "duration_ms": round(duration_ms, 2),
        "user_id": str(user.id),
        "user_username": user.username,
    }

    if log_context:
        log_data.update(
            {
                "notification_type": log_context.notification_type,
                "book_club_id": log_context.book_club_id,
                "book_club_name": log_context.book_club_name,
                "poll_id": log_context.poll_id,
                "meeting_id": log_context.meeting_id,
                "proposal_id": log_context.proposal_id,
                "source": log_context.source,
            }
        )

    if error_info:
        log_data.update(error_info)

    canonical_logger.info("notification.sent %s", _format_logfmt(log_data))


def send_to_user_devices(user: User, payload: dict[str, str]) -> None:
    """Push the payload to each of the user's devices once, even if a device is saved twice."""
    data = json.dumps(payload)
    for subscription in push_subscriptions_for(user):
        send_to_subscription(subscription, data, ttl=86400)


def send_notification(
    user: User,
    title: str,
    body: str,
    url: str | None = None,
    *,
    log_context: NotificationLogContext | None = None,
) -> bool:
    """Send a push notification to a user.

    Args:
        user: The user to notify.
        title: Notification title.
        body: Notification body text.
        url: Optional URL to open when notification is clicked.
        log_context: Optional context for canonical logging.

    Returns:
        True if notification was sent, False if user has no push subscription or send failed.
    """
    start_time = time.perf_counter()
    status = "unknown"
    error_info: dict[str, str] | None = None
    result = False

    try:
        # Count subscriptions before send to detect 410 (expired) responses.
        # The django-webpush library silently deletes expired subscriptions on 410,
        # so we detect this by checking if the count decreased after the send.
        subscriptions_before = PushInformation.objects.filter(user=user).count()
        if subscriptions_before == 0:
            status = "no_subscription"
            return False

        payload: dict[str, str] = {"head": title, "body": body}
        if url:
            # Make URL absolute if relative
            if url.startswith("/"):
                url = f"{settings.SITE_URL}{url}"
            payload["url"] = url

        try:
            send_to_user_devices(user, payload)

            # Check if subscriptions were deleted due to 410 responses
            subscriptions_after = PushInformation.objects.filter(user=user).count()
            expired_count = subscriptions_before - subscriptions_after

            if expired_count > 0:
                # Some subscriptions were expired and cleaned up by the library
                error_info = {"expired_subscriptions": str(expired_count)}
                if subscriptions_after == 0:
                    # All subscriptions were expired - notification didn't reach user
                    status = "subscription_expired"
                    result = False
                else:
                    # Some subscriptions expired but others succeeded
                    status = "partial_expired"
                    result = True
            else:
                status = "success"
                result = True
        except Exception as e:
            status = "failed"
            error_info = {"error": type(e).__name__, "error_detail": str(e)[:200]}
            logger.exception("Failed to send push notification to user %s", user.id)
            result = False
    finally:
        duration_ms = (time.perf_counter() - start_time) * 1000
        _emit_canonical_log(
            status=status,
            duration_ms=duration_ms,
            user=user,
            log_context=log_context,
            error_info=error_info,
        )

    return result
