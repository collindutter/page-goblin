"""Core application models."""

import uuid
from typing import ClassVar

from django.db import models


class TimestampedModel(models.Model):
    """Abstract base model with timestamp fields."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options."""

        abstract = True


class User(TimestampedModel):
    """User model representing application users."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=255, unique=True)
    phone = models.CharField(max_length=20, blank=True)
    display_name = models.CharField(max_length=255)

    def __str__(self) -> str:
        """Return string representation."""
        return self.username


class BookClub(TimestampedModel):
    """Book club model."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    members = models.ManyToManyField(
        User,
        through="BookClubMembership",
        related_name="book_clubs",
    )

    def __str__(self) -> str:
        """Return string representation."""
        return self.name


class BookClubMembership(TimestampedModel):
    """Junction table linking users to book clubs."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    is_admin = models.BooleanField(default=False)

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        unique_together: ClassVar = [["user", "book_club"]]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} - {self.book_club.name}"


class BookClubConfiguration(TimestampedModel):
    """Book club configuration settings."""

    book_club = models.OneToOneField(
        BookClub,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="configuration",
    )
    meeting_frequency_days = models.IntegerField()

    def __str__(self) -> str:
        """Return string representation."""
        return f"Config for {self.book_club.name}"


class Book(models.Model):
    """Book model."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=500)
    author = models.CharField(max_length=255)

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.title} by {self.author}"


class BookClubPoll(TimestampedModel):
    """Poll for selecting books in a book club."""

    class VotingType(models.TextChoices):
        """Voting type choices."""

        RANKED_CHOICE = "ranked_choice", "Ranked Choice"
        STANDARD = "standard", "Standard"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="polls",
    )
    owned_by_user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="owned_polls",
    )
    voting_type = models.CharField(
        max_length=20,
        choices=VotingType.choices,
        default=VotingType.STANDARD,
    )
    poll_closes_at = models.DateTimeField()

    def __str__(self) -> str:
        """Return string representation."""
        return f"Poll for {self.book_club.name} - closes {self.poll_closes_at}"


class BookClubPollOption(models.Model):
    """Options available in a book club poll."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    poll = models.ForeignKey(
        BookClubPoll,
        on_delete=models.CASCADE,
        related_name="options",
    )
    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name="poll_options",
    )
    option_index = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options."""

        ordering: ClassVar = ["option_index"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"Option {self.option_index}: {self.book.title}"


class BookClubPollVote(models.Model):
    """User's vote in a book club poll."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    poll = models.ForeignKey(
        BookClubPoll,
        on_delete=models.CASCADE,
        related_name="votes",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="poll_votes",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options."""

        unique_together: ClassVar = [["poll", "user"]]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username}'s vote on poll {self.poll.id}"


class BookClubPollVoteOption(models.Model):
    """Junction table for ranked voting options."""

    vote = models.ForeignKey(
        BookClubPollVote,
        on_delete=models.CASCADE,
        related_name="vote_options",
    )
    option = models.ForeignKey(
        BookClubPollOption,
        on_delete=models.CASCADE,
        related_name="vote_options",
    )
    rank = models.IntegerField()

    class Meta:
        """Meta options."""

        unique_together: ClassVar = [["vote", "option"], ["vote", "rank"]]
        ordering: ClassVar = ["rank"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"Rank {self.rank}: {self.option.book.title}"


class Meeting(models.Model):
    """Book club meeting."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="meetings",
    )
    in_charge_user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="meetings_in_charge",
    )
    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name="meetings",
    )
    meeting_at = models.DateTimeField()
    meeting_location = models.CharField(max_length=500)

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.book_club.name} - {self.book.title} on {self.meeting_at}"


class BookClubRating(models.Model):
    """User rating for a book club meeting."""

    meeting = models.ForeignKey(
        Meeting,
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    rated_by_user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="ratings_given",
    )
    rating = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options."""

        unique_together: ClassVar = [["meeting", "rated_by_user"]]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.rated_by_user.username}'s rating: {self.rating}"
