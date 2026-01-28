"""Scheduled notification model."""

from __future__ import annotations

import uuid
from typing import ClassVar

from django.db import models
from django.utils import timezone

from core.notifications.types import NotificationType


class ScheduledNotificationManager(models.Manager["ScheduledNotification"]):
    """Manager for ScheduledNotification model."""

    def pending(self) -> models.QuerySet[ScheduledNotification]:
        """Get notifications that are due to be sent.

        Returns:
            QuerySet of notifications where send_at has passed and not yet sent/canceled.
        """
        return self.filter(
            send_at__lte=timezone.now(),
            sent_at__isnull=True,
            canceled_at__isnull=True,
        )


class ScheduledNotification(models.Model):
    """A notification scheduled to be sent at a future time."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Who to notify
    user = models.ForeignKey(
        "core.User",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="scheduled_notifications",
        help_text="Specific user to notify (if null, notify whole book club)",
    )
    book_club = models.ForeignKey(
        "core.BookClub",
        on_delete=models.CASCADE,
        related_name="scheduled_notifications",
        help_text="Book club context (also used for bulk notifications)",
    )

    # What to send
    notification_type = models.CharField(
        max_length=50,
        choices=[(t.value, t.name) for t in NotificationType],
    )
    context_json = models.JSONField(
        default=dict,
        help_text="Serialized context for message generation (use string UUIDs)",
    )

    # When to send
    send_at = models.DateTimeField(db_index=True)

    # Status tracking
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)

    objects = ScheduledNotificationManager()

    class Meta:
        """Meta options for ScheduledNotification."""

        ordering: ClassVar = ["send_at"]
        indexes: ClassVar = [
            models.Index(fields=["send_at", "sent_at", "canceled_at"]),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        target = self.user or self.book_club
        return f"{self.notification_type} -> {target} at {self.send_at}"

    def cancel(self) -> None:
        """Cancel this scheduled notification."""
        self.canceled_at = timezone.now()
        self.save(update_fields=["canceled_at"])

    def mark_sent(self) -> None:
        """Mark this notification as sent."""
        self.sent_at = timezone.now()
        self.save(update_fields=["sent_at"])
