"""Low-level push notification sender."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.conf import settings
from webpush import send_user_notification
from webpush.models import PushInformation

if TYPE_CHECKING:
    from core.models import User

logger = logging.getLogger(__name__)


def send_notification(user: User, title: str, body: str, url: str | None = None) -> bool:
    """Send a push notification to a user.

    Args:
        user: The user to notify.
        title: Notification title.
        body: Notification body text.
        url: Optional URL to open when notification is clicked.

    Returns:
        True if notification was sent, False if user has no push subscription or send failed.
    """
    if not PushInformation.objects.filter(user=user).exists():
        return False

    payload: dict[str, str] = {"head": title, "body": body}
    if url:
        # Make URL absolute if relative
        if url.startswith("/"):
            url = f"{settings.SITE_URL}{url}"
        payload["url"] = url

    try:
        send_user_notification(user=user, payload=payload, ttl=86400)
    except Exception:
        logger.exception("Failed to send push notification to user %s", user.id)
        return False
    else:
        return True
