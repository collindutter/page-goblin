"""Scheduled notification models."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, ClassVar

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, models
from django.utils import timezone

from core.notifications.types import NotificationType

if TYPE_CHECKING:
    from core.models import User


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


class SentReminderRecordManager(models.Manager["SentReminderRecord"]):
    """Manager for SentReminderRecord model."""

    def has_been_sent(
        self,
        event: models.Model,
        notification_type: str,
        user: User | None,
    ) -> bool:
        """Check if a reminder has already been sent to a user for an event.

        Args:
            event: The event (poll, proposal, or meeting) to check.
            notification_type: The type of reminder notification.
            user: The user to check, or None for club-wide notifications.

        Returns:
            True if the reminder has already been sent.
        """
        content_type = ContentType.objects.get_for_model(event)
        return self.filter(
            content_type=content_type,
            object_id=event.pk,
            notification_type=notification_type,
            user=user,
        ).exists()

    def record_sent(
        self,
        event: models.Model,
        notification_type: str,
        user: User | None,
    ) -> SentReminderRecord | None:
        """Record that a reminder was sent to a user for an event.

        Uses get_or_create to handle race conditions gracefully.

        Args:
            event: The event (poll, proposal, or meeting).
            notification_type: The type of reminder notification.
            user: The user who was notified, or None for club-wide notifications.

        Returns:
            The created SentReminderRecord, or None if it already existed.
        """
        content_type = ContentType.objects.get_for_model(event)
        try:
            record, created = self.get_or_create(
                content_type=content_type,
                object_id=event.pk,
                notification_type=notification_type,
                user=user,
            )
        except IntegrityError:
            # Race condition: another process already created the record
            return None
        else:
            return record if created else None


class SentReminderRecord(models.Model):
    """Tracks which reminder notifications have been sent to prevent duplicates.

    This model uses a generic foreign key to reference the event (poll, proposal,
    or meeting) that triggered the reminder. Combined with the notification_type
    and user, this ensures each user only receives one reminder per event type.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Generic reference to the event (poll, proposal, or meeting)
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        help_text="The type of event (BookClubPoll, MeetingProposal, or Meeting)",
    )
    object_id = models.UUIDField(
        help_text="The UUID of the event",
    )
    event = GenericForeignKey("content_type", "object_id")

    # The type of reminder sent
    notification_type = models.CharField(
        max_length=50,
        help_text="The reminder type (e.g., poll_closing_soon, meeting_reminder)",
    )

    # Who was notified (null for club-wide notifications)
    user = models.ForeignKey(
        "core.User",
        on_delete=models.CASCADE,
        related_name="sent_reminder_records",
        null=True,
        blank=True,
        help_text="The user who received the reminder, or null for club-wide notifications",
    )

    # When
    sent_at = models.DateTimeField(auto_now_add=True)

    objects = SentReminderRecordManager()

    class Meta:
        """Meta options for SentReminderRecord."""

        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["content_type", "object_id", "notification_type", "user"],
                name="unique_reminder_per_user_per_event",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["content_type", "object_id", "notification_type"]),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.notification_type} -> {self.user} for {self.content_type}:{self.object_id}"
