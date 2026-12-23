"""Core application models."""

from __future__ import annotations

import logging
import math
import random
import secrets
import unicodedata
import urllib.parse
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from actstream import action
from actstream.models import Action
from calendar_link import CalendarEvent, CalendarGenerator
from django.conf import settings
from django.contrib.auth.models import AbstractUser, Group
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import IntegrityError, models, transaction
from django.db.models import BooleanField, Case, Count, Exists, F, OuterRef, Q, Value, When
from django.db.models.functions import Coalesce, Floor, Lower
from django.db.models.lookups import GreaterThanOrEqual, LessThanOrEqual
from django.utils import timezone

from core.club_settings_management import ClubSettingsManagementMixin
from core.management_actions import ManagementActionManager
from core.meeting_management import MeetingManagementMixin
from core.notifications import NotificationType, notify_book_club, notify_user
from core.notifications.models import SentReminderRecord
from core.poll_management import PollManagementMixin
from core.recommendation_management import RecommendationManagementMixin
from core.services.club_activity import recent_member_activity
from core.services.rcv import RCVBordaPoints, RCVResult, RCVRoundResult, RCVVoteTransfer
from core.services.wrapped import ClubWrapped, build_club_wrapped, year_window
from core.stickers import FIRST_RATING, STICKER_CHOICES, STREAK_TIERS, StickerDefinition, get_sticker, streak_slug
from core.utils import render_markdown
from core.whats_new import Release, releases_since, version_key

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from django.db.backends.base.base import BaseDatabaseWrapper
    from django.db.models.sql.compiler import SQLCompiler
    from django.http import HttpRequest
    from django.utils.safestring import SafeString

logger = logging.getLogger(__name__)

# Maximum number of recent activities to display
# Recent Activity on a club's Overview is a short preview; See all has the full feed
MAX_RECENT_ACTIVITIES = 3

# Longest note a member can add when suggesting a book for a poll
SUGGESTION_NOTE_MAX_LENGTH = 280


def management_action_token() -> str:
    """Preserve the token default referenced by historical migration 0076."""
    return secrets.token_hex(6)


def profile_picture_upload_path(instance: User, filename: str) -> str:
    """Generate unique upload path for user profile pictures.

    Args:
        instance: User instance
        filename: Original uploaded filename

    Returns:
        Unique path like: profile_pictures/<user_id>/<uuid>.jpg
    """
    ext = filename.rsplit(".", 1)[-1].lower()
    unique_filename = f"{uuid.uuid4()}.{ext}"
    return f"profile-pictures/{instance.id}/{unique_filename}"


def club_picture_upload_path(instance: BookClub, filename: str) -> str:
    """Generate unique upload path for book club pictures.

    Args:
        instance: BookClub instance
        filename: Original uploaded filename

    Returns:
        Unique path like: club_pictures/<club_id>/<uuid>.jpg
    """
    ext = filename.rsplit(".", 1)[-1].lower()
    unique_filename = f"{uuid.uuid4()}.{ext}"
    return f"club_pictures/{instance.id}/{unique_filename}"


def feedback_screenshot_upload_path(instance: UserFeedback, filename: str) -> str:
    """Generate unique upload path for feedback screenshots.

    Args:
        instance: UserFeedback instance
        filename: Original uploaded filename

    Returns:
        Unique path like: feedback-screenshots/<user_id>/<uuid>.jpg
    """
    ext = filename.rsplit(".", 1)[-1].lower()
    unique_filename = f"{uuid.uuid4()}.{ext}"
    return f"feedback-screenshots/{instance.user_id}/{unique_filename}"


def current_app_version() -> str:
    """Return the running app version; new users start caught up on release notes."""
    return settings.APP_VERSION


class TimestampedModel(models.Model):
    """Abstract base model with timestamp fields."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options."""

        abstract = True


class User(AbstractUser):
    """Custom user model extending Django's AbstractUser.

    This is the authentication user model for the entire application.
    Adds Goodreads profile URL to allow members to share their reading profiles.
    Supports optional profile picture uploads.
    """

    goodreads_url = models.URLField(blank=True, max_length=500)
    profile_picture = models.ImageField(
        upload_to=profile_picture_upload_path,
        blank=True,
        null=True,
        help_text="Profile picture (max 10MB upload, all image formats accepted)",
    )

    # Demo session fields
    is_demo = models.BooleanField(
        default=False,
        help_text="Whether this is an ephemeral demo user",
    )
    demo_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this demo session expires (null for non-demo users)",
    )

    # Activity tracking
    last_active = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the user was last seen on the site",
    )

    # Notification preferences
    notify_sticker_awarded = models.BooleanField(
        default=True,
        help_text="Send a push notification when the user earns a sticker",
    )

    # What's new page
    last_used_version = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="The app version this user was on the last time they used the site",
    )
    whats_new_seen_version = models.CharField(
        max_length=32,
        default=current_app_version,
        help_text="The newest version whose release notes this user has seen or dismissed",
    )

    def unseen_releases(self) -> list[Release]:
        """Releases with notes this user hasn't caught up on yet, newest first."""
        return releases_since(self.whats_new_seen_version or settings.APP_VERSION)

    def mark_whats_new_seen(self) -> None:
        """Record that the user has caught up on release notes up to the running version."""
        if version_key(self.whats_new_seen_version) >= version_key(settings.APP_VERSION):
            return
        self.whats_new_seen_version = settings.APP_VERSION
        self.save(update_fields=["whats_new_seen_version"])

    def record_version_used(self) -> None:
        """Remember which version of the app the user is on now."""
        if self.last_used_version == settings.APP_VERSION:
            return
        self.last_used_version = settings.APP_VERSION
        self.save(update_fields=["last_used_version"])

    notify_meeting_rsvp = models.BooleanField(
        default=True,
        help_text="Send a push notification when someone RSVPs to a meeting the user leads",
    )
    notify_rate_place = models.BooleanField(
        default=True,
        help_text="Send a push notification the morning after a meeting asking the user to rate its place",
    )

    class RatingScalePreference(models.TextChoices):
        """Which scale a member rates books on."""

        CLUB = "club", "Use each club's scale"
        FIVE_STAR = "five_star", "5 stars"
        TEN_POINT = "ten_point", "10 points"
        CUSTOM = "custom", "My own words"

    rating_scale_preference = models.CharField(
        max_length=20,
        choices=RatingScalePreference.choices,
        default=RatingScalePreference.CLUB,
        db_default=RatingScalePreference.CLUB,
        help_text="The scale this member rates books on. Clubs convert every rating to their own scale.",
    )

    def get_rating_scale_for(
        self,
        book_club: BookClub,
        existing_rating: BookClubRating | None = None,
    ) -> RatingScaleSpec:
        """Return the scale this member rates on in a club.

        A member who picked a personal scale always rates on it; with their own words, that is the
        newest version of those words. A member who follows the club rates on the club's scale, except
        that passing their existing 5-star or 10-point rating keeps the form on that rating's scale,
        so the current book card still shows a rating made before the club changed its scale.

        Args:
            book_club: The club the rating is for.
            existing_rating: The member's rating for the book, when the form should keep its scale.

        Returns:
            The scale to show the rating form in and to save the rating on.
        """
        preference = self.rating_scale_preference
        if preference == self.RatingScalePreference.FIVE_STAR:
            return RatingScaleSpec(BookClubRating.RatingScale.FIVE_STAR)
        if preference == self.RatingScalePreference.TEN_POINT:
            return RatingScaleSpec(BookClubRating.RatingScale.TEN_POINT)
        if preference == self.RatingScalePreference.CUSTOM:
            version = CustomRatingScaleVersion.objects.current_for(self)
            if version is not None:
                return RatingScaleSpec(BookClubRating.RatingScale.CUSTOM, version)
        if (
            existing_rating is not None
            and existing_rating.rating is not None
            and existing_rating.rating_scale != BookClubRating.RatingScale.CUSTOM
        ):
            return RatingScaleSpec(existing_rating.rating_scale)
        return RatingScaleSpec.for_club(book_club)

    @property
    def display_name(self) -> str:
        """What to call this member on the site: their real name if they set one, else their username."""
        return self.get_full_name().strip() or self.username

    def has_rated_a_book(self) -> bool:
        """Whether this member has rated any book in any club, so one-time rating tips can stop."""
        return BookClubRating.objects.filter(rated_by_user=self, rating__isnull=False).exists()

    def get_profile_picture_url(self) -> str | None:
        """Get the URL for the user's profile picture.

        Returns:
            The URL if profile picture exists, None otherwise.
        """
        if self.profile_picture:
            return self.profile_picture.url
        return None


class UserFeedback(TimestampedModel):
    """User feedback submissions for ideas, bugs, and usability issues."""

    class FeedbackType(models.TextChoices):
        """Feedback type choices."""

        IDEA = "idea", "Idea"
        BUG = "bug", "Bug"
        CHALLENGE = "challenge", "Challenging Experience"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="feedback_submissions")
    feedback_type = models.CharField(max_length=20, choices=FeedbackType.choices)
    description = models.TextField(max_length=5000)
    screenshot = models.ImageField(upload_to=feedback_screenshot_upload_path, blank=True, null=True)
    email_sent = models.BooleanField(default=False)
    email_sent_at = models.DateTimeField(null=True, blank=True)
    git_commit_sha = models.CharField(max_length=40, blank=True, default="")

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        ordering: ClassVar = ["-created_at"]
        verbose_name = "User Feedback"
        verbose_name_plural = "User Feedback"

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.get_feedback_type_display()} from {self.user.username}"


class BookClubQuerySet(models.QuerySet):
    """Custom QuerySet for BookClub."""

    def with_configuration(self) -> Self:
        """Eagerly load configuration."""
        return self.select_related("configuration")

    def with_members(self) -> Self:
        """Eagerly load all members with optimized prefetch."""
        return self.prefetch_related(
            models.Prefetch(
                "memberships",
                queryset=BookClubMembership.objects.select_related("user", "role").order_by(
                    models.Case(
                        models.When(role__role_type=BookClubRole.RoleType.ADMIN, then=0),
                        default=1,
                        output_field=models.IntegerField(),
                    ),
                    "user__username",
                ),
            ),
        )

    def with_current_book(self) -> Self:
        """Eagerly load current book."""
        return self.select_related("current_book")

    def shared_by(self, user: User, other: User) -> Self:
        """Filter to clubs that both users are members of.

        Args:
            user: One of the two users.
            other: The other user.

        Returns:
            Clubs with a membership for each user, ordered by name.
        """
        return self.filter(memberships__user=user).filter(memberships__user=other).distinct().order_by(Lower("name"))


class BookClubManager(models.Manager["BookClub"]):
    """Custom manager for BookClub."""

    def get_queryset(self) -> BookClubQuerySet:
        """Return custom QuerySet."""
        return BookClubQuerySet(self.model, using=self._db)

    def with_configuration(self) -> BookClubQuerySet:
        """Get queryset with configuration eagerly loaded."""
        return self.get_queryset().with_configuration()

    def with_members(self) -> BookClubQuerySet:
        """Get queryset with members eagerly loaded."""
        return self.get_queryset().with_members()

    def with_current_book(self) -> BookClubQuerySet:
        """Get queryset with current book eagerly loaded."""
        return self.get_queryset().with_current_book()

    def shared_by(self, user: User, other: User) -> BookClubQuerySet:
        """Get clubs that both users are members of."""
        return self.get_queryset().shared_by(user, other)

    def create_with_admin(
        self,
        name: str,
        admin_user: User,
    ) -> BookClub:
        """Create a new book club with configuration and admin user.

        All database operations are atomic - either all succeed or all fail.

        Args:
            name: The name of the book club.
            admin_user: The user who will be the initial admin.

        Returns:
            The created book club instance.
        """
        with transaction.atomic():
            shortcode = BookClub.generate_unique_shortcode()
            book_club = self.create(name=name, shortcode=shortcode)
            BookClubConfiguration.objects.create(
                book_club=book_club,
            )
            # Get the admin role (created by signal on book_club.save())
            admin_role = book_club.get_role(BookClubRole.RoleType.ADMIN)
            BookClubMembership.objects.create(
                user=admin_user,
                book_club=book_club,
                role=admin_role,
            )
        return book_club


BYLAWS_MAX_LENGTH = 10_000


class BookClub(TimestampedModel):
    """Book club model."""

    # Character set for shortcode generation (excludes confusing characters: 0, O, 1, I, l)
    SHORTCODE_CHARSET: ClassVar[str] = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    SHORTCODE_LENGTH: ClassVar[int] = 6

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    shortcode = models.CharField(
        max_length=6,
        unique=True,
        db_index=True,
        help_text="Unique 6-character join code for this book club",
    )
    members = models.ManyToManyField(
        User,
        through="BookClubMembership",
        related_name="book_clubs",
    )
    current_book = models.ForeignKey(
        "Book",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="current_for_book_clubs",
    )
    club_picture = models.ImageField(
        upload_to=club_picture_upload_path,
        blank=True,
        null=True,
        help_text="Book club picture (max 10MB upload, all image formats accepted)",
    )
    bylaws = models.TextField(
        blank=True,
        default="",
        max_length=BYLAWS_MAX_LENGTH,
        help_text="Freeform club rules written by admins and shown to members on the Overview tab",
    )

    objects = BookClubManager()

    if TYPE_CHECKING:
        memberships: models.Manager[BookClubMembership]
        rotations: models.Manager[BookClubRotation]
        roles: models.Manager[BookClubRole]

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        permissions: ClassVar = [
            ("view_book_club", "Can view book club details"),
            ("manage_polls", "Can create and manage polls"),
            ("manage_meetings", "Can schedule and manage meetings"),
            ("set_current_book", "Can set the current book"),
            ("manage_members", "Can add/remove members and change roles"),
            ("manage_club_settings", "Can edit club name, picture, and configuration"),
            ("manage_book_club", "Full admin access (legacy, kept for backward compat)"),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return self.name

    def get_club_picture_url(self) -> str | None:
        """Get the URL for the book club's picture.

        Returns:
            The URL if club picture exists, None otherwise.
        """
        if self.club_picture:
            return self.club_picture.url
        return None

    @classmethod
    def generate_unique_shortcode(cls) -> str:
        """Generate a globally unique shortcode for a book club.

        Uses cryptographically secure random generation with collision detection.

        Returns:
            A unique 6-character shortcode.

        Raises:
            RuntimeError: If unable to generate a unique code after 10 attempts.
        """
        max_attempts = 10
        for _attempt in range(max_attempts):
            shortcode = "".join(secrets.choice(cls.SHORTCODE_CHARSET) for _ in range(cls.SHORTCODE_LENGTH))
            if not cls.objects.filter(shortcode=shortcode).exists():
                return shortcode

        msg = "Unable to generate unique shortcode after maximum attempts"
        raise RuntimeError(msg)

    def add_member(
        self,
        user: User,
        *,
        added_by_user: User,
        as_admin: bool = False,
    ) -> tuple[BookClubMembership, bool]:
        """Add a member to the book club.

        Args:
            user: The user to add as a member.
            added_by_user: The user who is adding this member.
            as_admin: Whether to add as admin (defaults to False for regular member).

        Returns:
            Tuple of (membership, created) where created is True if a new membership was created.

        Raises:
            ValueError: If user is already a member.
        """
        # Get the appropriate role for this membership
        role_type = BookClubRole.RoleType.ADMIN if as_admin else BookClubRole.RoleType.MEMBER
        try:
            role = self.get_role(role_type)
        except BookClubRole.DoesNotExist:
            role = None

        membership, created = BookClubMembership.objects.get_or_create(
            user=user,
            book_club=self,
            defaults={"role": role},
        )
        if not created:
            msg = f"{user.username} is already a member of this book club."
            raise ValueError(msg)

        # Log activity - distinguish between self-join and admin-add
        if added_by_user == user:
            # User joined themselves (via shortcode or link)
            action.send(
                user,
                verb="joined via link",
                action_object=self,
            )
        else:
            # Admin added the user
            action.send(
                added_by_user,
                verb="added member",
                target=user,
                action_object=self,
            )

            # Notify the user they were added to the book club
            notify_user(user, NotificationType.MEMBER_ADDED_BY_ADMIN, {"book_club": self})

        # Send push notification to announce new member to other club members
        notify_book_club(
            self,
            NotificationType.MEMBER_ADDED_ANNOUNCEMENT,
            {"book_club": self, "new_member": user},
            exclude_users=[user, added_by_user],
        )

        return membership, created

    def is_member(self, user: User) -> bool:
        """Check if a user is a member of this book club.

        Args:
            user: The user to check.

        Returns:
            True if the user is a member, False otherwise.
        """
        return self.memberships.filter(user=user).exists()

    def can_user_manage(self, user: User) -> bool:
        """Check if a user can manage this book club (admin permission).

        Uses django-guardian object-level permissions via group membership.
        This is the preferred method over checking is_admin directly.

        Args:
            user: The user to check.

        Returns:
            True if the user has manage_book_club permission, False otherwise.
        """
        return user.has_perm("core.manage_book_club", self)

    def can_user_view(self, user: User) -> bool:
        """Check if a user can view this book club.

        Uses django-guardian object-level permissions.

        Args:
            user: The user to check.

        Returns:
            True if the user has view_book_club permission, False otherwise.
        """
        return user.has_perm("core.view_book_club", self)

    def can_user_manage_polls(self, user: User) -> bool:
        """Check if a user can manage polls in this book club.

        Args:
            user: The user to check.

        Returns:
            True if the user has manage_polls permission, False otherwise.
        """
        return user.has_perm("core.manage_polls", self)

    def can_user_manage_meetings(self, user: User) -> bool:
        """Check if a user can manage meetings in this book club.

        Args:
            user: The user to check.

        Returns:
            True if the user has manage_meetings permission, False otherwise.
        """
        return user.has_perm("core.manage_meetings", self)

    def can_user_set_current_book(self, user: User) -> bool:
        """Check if a user can set the current book in this book club.

        Args:
            user: The user to check.

        Returns:
            True if the user has set_current_book permission, False otherwise.
        """
        return user.has_perm("core.set_current_book", self)

    def can_user_manage_members(self, user: User) -> bool:
        """Check if a user can manage members in this book club.

        Args:
            user: The user to check.

        Returns:
            True if the user has manage_members permission, False otherwise.
        """
        return user.has_perm("core.manage_members", self)

    def can_user_manage_club_settings(self, user: User) -> bool:
        """Check if a user can manage club settings.

        Args:
            user: The user to check.

        Returns:
            True if the user has manage_club_settings permission, False otherwise.
        """
        return user.has_perm("core.manage_club_settings", self)

    def is_admin(self, user: User) -> bool:
        """Check if a user has the admin role in this book club.

        This checks the actual role assignment, not the effective permission.
        Superusers are NOT automatically admins - they must have the admin role.

        Args:
            user: The user to check.

        Returns:
            True if the user has the admin role, False otherwise.
        """
        membership = self.memberships.filter(user=user).select_related("role").first()
        return membership is not None and membership.is_admin

    def is_admin_or_manager(self, user: User) -> bool:
        """Check if a user has the admin or manager role in this book club.

        This checks the actual role assignment, not the effective permission.
        Superusers are NOT automatically admins/managers - they must have the role.

        Args:
            user: The user to check.

        Returns:
            True if the user has the admin or manager role, False otherwise.
        """
        membership = self.memberships.filter(user=user).select_related("role").first()
        return membership is not None and (membership.is_admin or membership.is_manager)

    def get_role(self, role_type: str) -> BookClubRole:
        """Get a role by type for this book club.

        Args:
            role_type: The role type to look up (e.g., "member", "admin").

        Returns:
            The BookClubRole instance with the specified type.

        Raises:
            BookClubRole.DoesNotExist: If no role with the given type exists for this book club.
        """
        return self.roles.get(role_type=role_type)

    def get_membership(self, user: User) -> BookClubMembership | None:
        """Get the membership for a user, or None if not a member.

        Args:
            user: The user to look up.

        Returns:
            The membership object if the user is a member, None otherwise.
        """
        try:
            return self.memberships.get(user=user)
        except BookClubMembership.DoesNotExist:
            return None

    @property
    def bylaws_html(self) -> SafeString:
        """Return the bylaws rendered from Markdown as sanitized HTML for templates."""
        return render_markdown(self.bylaws)

    def get_management_context(self, actor: User) -> dict[str, object]:
        """Expose only this authenticated member's club context to tool adapters."""
        current_actor = User.objects.filter(pk=actor.pk, is_active=True, is_demo=False).first()
        if current_actor is None or not self.is_member(current_actor):
            raise PermissionError
        actor = current_actor
        club = BookClub.objects.select_related("current_book").get(pk=self.pk)
        membership = club.get_membership(actor)
        book = club.current_book
        return {
            "as_of": timezone.now().isoformat(),
            "club_id": str(club.pk),
            "club": club.name,
            "current_book": {"id": str(book.pk), "title": book.title, "author": book.author} if book else None,
            "can_manage": bool(membership and (membership.is_admin or membership.is_manager)),
            "can_change_settings": bool(membership and membership.is_admin),
            "bylaws": club.bylaws,
            "settings": BookClubConfiguration.objects.settings_for_agent(club),
        }

    def rename(self, new_name: str, renamed_by: User) -> bool:
        """Rename the club and log it in the activity feed. Returns False when the name is unchanged."""
        old_name = self.name
        if new_name == old_name:
            return False
        self.name = new_name
        self.save()
        action.send(renamed_by, verb=f'renamed book club "{new_name}" from "{old_name}"', action_object=self)
        return True

    def set_bylaws(self, new_bylaws: str, changed_by: User) -> bool:
        """Save the club's bylaws and log it so members can see when the rules change.

        Returns False when the bylaws are unchanged.
        """
        old_bylaws = self.bylaws
        if new_bylaws == old_bylaws:
            return False
        self.bylaws = new_bylaws
        self.save(update_fields=["bylaws", "updated_at"])
        if not new_bylaws:
            verb = "removed the club bylaws"
        elif not old_bylaws:
            verb = "added club bylaws"
        else:
            verb = "updated the club bylaws"
        action.send(changed_by, verb=verb, action_object=self)
        return True

    def get_members_data(self) -> list[dict]:
        """Get formatted member data for display.

        Returns:
            List of dicts containing user, is_admin, and joined_at fields,
            ordered by admin status and username.
        """
        memberships = self.memberships.select_related("user", "role").order_by(
            models.Case(
                models.When(role__role_type=BookClubRole.RoleType.ADMIN, then=0),
                default=1,
                output_field=models.IntegerField(),
            ),
            "user__username",
        )
        return [
            {
                "user": m.user,
                "is_admin": m.is_admin,
                "joined_at": m.created_at,
            }
            for m in memberships
        ]

    def get_configuration(self) -> BookClubConfiguration | None:
        """Get configuration or None if not set.

        Returns:
            The book club configuration if it exists, None otherwise.
        """
        return getattr(self, "configuration", None)

    def can_rate_book(self, book: Book) -> bool:
        """Check if a book can be rated.

        A book can be rated if:
        1. It is the current book, OR
        2. It is the previous book (open history entry) and its meeting hasn't passed + 1 day, OR
        3. It has an upcoming meeting in this book club, OR
        4. It was current within the last day (minimal fallback buffer)

        Args:
            book: The book to check.

        Returns:
            True if the book can be rated.
        """
        # Current book - always ratable
        if self.current_book_id == book.id:
            return True

        # Previous book - has an open (unclosed) history entry
        if self.current_book_history.filter(book=book, closed_at__isnull=True).exists():
            # But if its meeting has already passed + 1 day, no longer rateable
            meeting_cutoff = timezone.now() - timedelta(days=1)
            most_recent_meeting = self.meetings.filter(book=book).order_by("-meeting_at").first()
            return not (most_recent_meeting and most_recent_meeting.meeting_at < meeting_cutoff)

        # Has upcoming meeting - ratable
        if self.meetings.filter(book=book, meeting_at__gte=timezone.now()).exists():
            return True

        # Fallback: was current within the last day
        grace_cutoff = timezone.now() - timedelta(days=1)
        return self.current_book_history.filter(
            book=book,
            closed_at__gte=grace_cutoff,
        ).exists()

    def can_recommend_from(self, book: Book) -> bool:
        """Check if members can add "if you liked this, try that" recommendations for a book.

        Recommendations hang off books the club has read, so the book must have been the
        club's current book at some point (including the book being read now).

        Args:
            book: The club book to check.

        Returns:
            True if the book has been this club's current book.
        """
        return self.current_book_history.filter(book=book).exists()

    def get_book_suggestion_history(self, book: Book) -> list[dict[str, Any]]:
        """List every time this club suggested or picked a book, newest first.

        Covers each poll the book appeared in (who suggested it, when, and whether
        that poll picked it) and each time it was made the current book without a poll.

        Args:
            book: The book to look up.

        Returns:
            A list of dicts with keys:
                - poll: The BookClubPoll, or None for a pick made without a poll
                - suggested_by: The User who suggested it, or None if unknown
                - suggested_at: When it was suggested (or set, for a pick without a poll)
                - picked: True if this poll (or manual pick) made it the club's book
                - status: "picked", "not_picked", "open" or "canceled"
        """
        picked_poll_ids = set(
            self.current_book_history.filter(book=book, set_from_poll__isnull=False).values_list(
                "set_from_poll_id", flat=True
            )
        )
        entries: list[dict[str, Any]] = []
        options = BookClubPollOption.objects.filter(poll__book_club=self, book=book).select_related(
            "poll", "added_by_user"
        )
        for option in options:
            poll = option.poll
            picked = poll.id in picked_poll_ids
            if picked:
                status = "picked"
            elif poll.status == BookClubPoll.Status.CANCELLED:
                status = "canceled"
            elif not poll.is_closed():
                status = "open"
            else:
                status = "not_picked"
            entries.append(
                {
                    "poll": poll,
                    "suggested_by": option.added_by_user,
                    "suggested_at": option.created_at,
                    "picked": picked,
                    "status": status,
                    "sort_at": poll.poll_closes_at,
                }
            )
        manual_picks = self.current_book_history.filter(book=book, set_from_poll__isnull=True).select_related(
            "suggested_by_user"
        )
        entries.extend(
            {
                "poll": None,
                "suggested_by": history.suggested_by_user,
                "suggested_at": history.set_at,
                "picked": True,
                "status": "picked",
                "sort_at": history.set_at,
            }
            for history in manual_picks
        )
        entries.sort(key=lambda entry: entry["sort_at"], reverse=True)
        return entries

    def can_rate_book_historically(self, book: Book, user: User) -> bool:
        """Check if a user can add a historical rating for a book the club already read.

        Historical ratings let members rate books whose rating window has closed,
        for example books the club read before they joined or before the club
        started tracking ratings. A historical rating is allowed when:
        1. The book is no longer open for regular ratings, AND
        2. The club has read the book (it has a closed reading period), AND
        3. The user has no rating from the regular window (no record, a
           "didn't read" record without a value, or an existing historical rating)

        Args:
            book: The book to check.
            user: The user who wants to rate the book.

        Returns:
            True if the user can add, change or remove a historical rating.
        """
        if self.can_rate_book(book):
            return False

        if not self.current_book_history.filter(book=book, closed_at__isnull=False).exists():
            return False

        existing = self.ratings.filter(book=book, rated_by_user=user).first()
        return existing is None or existing.rating is None or existing.is_historical

    def get_book_pending_rating_closure(self) -> Book | None:
        """Get the book whose ratings will close when a new current book is set.

        Returns the book with an open history entry that is NOT the current book
        (i.e., the "previous" book that would become "two books ago"). Returns None
        if no such book exists or if the book's meeting already passed + 1 day.

        Side effect: Closes any stale previous book entries whose grace period has expired.

        Returns:
            The book whose ratings will close, or None.
        """
        if not self.current_book_id:
            return None

        # Close any stale entries first (lazy closure)
        self.close_stale_previous_book_entries()

        entry = (
            self.current_book_history.filter(closed_at__isnull=True)
            .exclude(book_id=self.current_book_id)
            .select_related("book")
            .first()
        )
        if not entry:
            return None

        # If the book's meeting already passed + 1d, it's already effectively closed
        meeting_cutoff = timezone.now() - timedelta(days=1)
        most_recent_meeting = self.meetings.filter(book=entry.book).order_by("-meeting_at").first()
        if most_recent_meeting and most_recent_meeting.meeting_at < meeting_cutoff:
            return None

        return entry.book

    def close_stale_previous_book_entries(self) -> int:
        """Close previous book entries whose grace period has expired.

        This handles the "lazy closure" of previous books that should have been
        closed when their rating window ended. A previous book is stale if its
        most recent meeting has passed + 1 day.

        Books without meetings are NOT auto-closed - they remain as "previous"
        until a new current book is set.

        Returns:
            Number of entries closed.
        """
        if not self.current_book_id:
            return 0

        # Find entries that are open but NOT the current book (i.e., "previous" books)
        stale_entries = (
            self.current_book_history.filter(closed_at__isnull=True)
            .exclude(book_id=self.current_book_id)
            .select_related("book")
        )

        closed_count = 0
        now = timezone.now()
        meeting_cutoff = now - timedelta(days=1)

        for entry in stale_entries:
            most_recent_meeting = self.meetings.filter(book=entry.book).order_by("-meeting_at").first()

            # Only close if there's a meeting that passed + 1 day
            if most_recent_meeting and most_recent_meeting.meeting_at < meeting_cutoff:
                entry.closed_at = now
                entry.save(update_fields=["closed_at"])
                closed_count += 1

        return closed_count

    def set_current_book(
        self,
        book: Book,
        set_by_user: User,
        poll: BookClubPoll | None = None,
        suggested_by_user: User | None = None,
    ) -> Self:
        """Set the current book for this book club and record in history.

        Args:
            book: The book to set as current.
            set_by_user: The admin or manager user setting the book.
            poll: Optional poll that resulted in this book being selected.
            suggested_by_user: Optional user who suggested this book (auto-detected from poll if provided).

        Returns:
            The updated BookClub instance.

        Raises:
            PermissionError: If the user is not an admin or manager of this book club.
        """
        if not self.is_admin_or_manager(set_by_user):
            msg = f"{set_by_user.username} is not an admin or manager of this book club."
            raise PermissionError(msg)

        # If a poll is provided, look up who suggested the winning book
        if poll and not suggested_by_user:
            poll_option = BookClubPollOption.objects.filter(poll=poll, book=book).first()
            if poll_option:
                suggested_by_user = poll_option.added_by_user

        with transaction.atomic():
            # Close "two books ago": any open history entries that are NOT the current book.
            # The current book's entry stays open as the "previous" book for the new current book.
            if self.current_book_id:
                self.current_book_history.filter(closed_at__isnull=True).exclude(book_id=self.current_book_id).update(
                    closed_at=timezone.now()
                )

            self.current_book = book
            self.save(update_fields=["current_book", "updated_at"])

            BookClubCurrentBookHistory.objects.create(
                book_club=self,
                book=book,
                set_by_user=set_by_user,
                set_from_poll=poll,
                suggested_by_user=suggested_by_user,
            )

            # Log activity
            action.send(
                set_by_user,
                verb="set current book",
                target=book,
                action_object=self,
            )

            transaction.on_commit(
                partial(
                    notify_book_club,
                    self,
                    NotificationType.NEW_CURRENT_BOOK,
                    {"book": book, "book_club": self},
                    exclude_users=[set_by_user],
                ),
                robust=True,
            )

        return self

    def clear_current_book(self, cleared_by_user: User) -> tuple[Self, Book | None]:
        """Clear the current book for this book club and record activity.

        Args:
            cleared_by_user: The admin or manager user clearing the book.

        Returns:
            Tuple of (updated BookClub instance, previous book if any).

        Raises:
            PermissionError: If the user is not an admin or manager of this book club.
        """
        if not self.is_admin_or_manager(cleared_by_user):
            msg = f"{cleared_by_user.username} is not an admin or manager of this book club."
            raise PermissionError(msg)

        previous_book = self.current_book

        with transaction.atomic():
            # Close all open history entries (current + previous book)
            self.current_book_history.filter(closed_at__isnull=True).update(closed_at=timezone.now())

            self.current_book = None
            self.save(update_fields=["current_book", "updated_at"])

            # Log activity if there was a book to clear
            if previous_book:
                action.send(
                    cleared_by_user,
                    verb="cleared current book",
                    target=previous_book,
                    action_object=self,
                )

        return self, previous_book

    def get_available_books_for_override(self) -> models.QuerySet[Book]:
        """Get books that can be selected as current book for this club.

        Returns books from polls or reading history that can be selected for
        manual override. This allows admins to re-open ratings for previously
        read books by setting them as current again.

        Returns:
            QuerySet of Book objects from polls or reading history.
        """
        # Get books from polls
        poll_books = Book.objects.filter(poll_options__poll__book_club=self)
        # Get books from reading history
        history_books = Book.objects.filter(book_club_history__book_club=self)
        # Combine and deduplicate
        return (poll_books | history_books).distinct().order_by("title")

    def get_current_book_history(self) -> models.QuerySet[BookClubCurrentBookHistory]:
        """Get the history of current book changes with eager loading.

        Returns:
            QuerySet of history entries ordered by most recent first.
        """
        return self.current_book_history.select_related(
            "book",
            "set_by_user",
            "set_from_poll",
        )

    def get_reading_history(self) -> list[dict]:
        """Get the reading history for this book club with member ratings.

        Returns a list of unique books that have been read (closed_at is set), ordered by
        most recently closed first. Each book appears only once, using its most recent
        closed_at date. Each entry includes the book, closed date, and ratings.

        Ratings are normalized to the club's current rating scale when calculating averages.

        Returns:
            List of dicts with keys:
                - book: Book instance
                - history_entry: BookClubCurrentBookHistory instance (most recent)
                - closed_at: datetime when the book stopped being current (most recent)
                - set_at: datetime when the book became current (most recent period)
                - ratings: List of dicts with 'user', 'rating' (None if not rated),
                  'rating_display' (on the club's scale), 'own_rating_display' (as the member
                  entered it) and 'is_historical' keys
                - average_rating: Average of all ratings normalized to current scale (None if no ratings)
                - max_rating_value: Maximum rating value based on current club scale (5 or 10)
        """
        # Close any stale previous book entries so they appear in history
        self.close_stale_previous_book_entries()

        # Get current scale from configuration
        config = self.get_configuration()
        current_scale = config.rating_scale_type if config else BookClubConfiguration.RatingScaleType.FIVE_STAR
        max_rating_value = 5 if current_scale == BookClubConfiguration.RatingScaleType.FIVE_STAR else 10

        # Get all closed history entries (books that are no longer current)
        history_entries = (
            self.current_book_history.filter(closed_at__isnull=False).select_related("book").order_by("-closed_at")
        )

        # Deduplicate by book - keep only the most recent entry per book
        seen_books: set[UUID] = set()
        unique_entries = []
        for entry in history_entries:
            if entry.book_id not in seen_books:
                seen_books.add(entry.book_id)
                unique_entries.append(entry)

        # Get all ratings for this book club, grouped by book
        ratings_by_book: dict[UUID, list[BookClubRating]] = {}
        for rating in BookClubRating.objects.filter(book_club=self).select_related("rated_by_user"):
            book_id = rating.book_id
            if book_id not in ratings_by_book:
                ratings_by_book[book_id] = []
            ratings_by_book[book_id].append(rating)

        history = []
        for entry in unique_entries:
            # Get ratings for this book
            book_ratings = ratings_by_book.get(entry.book_id, [])
            ratings_data = [
                {
                    "user": rating.rated_by_user,
                    "rating": rating.rating,
                    "rating_display": rating.display_on_scale(current_scale),
                    "own_rating_display": rating.rating_display,
                    "is_historical": rating.is_historical,
                }
                for rating in book_ratings
            ]

            # Calculate average rating normalized to current scale
            normalized_ratings = [
                normalized
                for rating in book_ratings
                if rating.rating is not None and (normalized := rating.normalize_rating(current_scale)) is not None
            ]
            average_rating = sum(normalized_ratings) / len(normalized_ratings) if normalized_ratings else None

            history.append(
                {
                    "book": entry.book,
                    "history_entry": entry,
                    "closed_at": entry.closed_at,
                    "set_at": entry.set_at,
                    "ratings": ratings_data,
                    "average_rating": average_rating,
                    "max_rating_value": max_rating_value,
                },
            )

        return history

    def get_all_books(self) -> models.QuerySet[Book]:
        """Get all books ever associated with this book club.

        Returns books from:
        - Poll options (books suggested in any poll)
        - Reading history (books that were set as current)

        Returns:
            QuerySet of Book objects, ordered by most recently added.
        """
        # Get book IDs from poll options
        poll_book_ids = self.polls.values_list("options__book_id", flat=True)

        # Get book IDs from reading history
        history_book_ids = self.current_book_history.values_list("book_id", flat=True)

        # Combine and get unique books
        return (
            Book.objects.filter(models.Q(id__in=poll_book_ids) | models.Q(id__in=history_book_ids))
            .distinct()
            .annotate(last_added=models.Max("poll_options__created_at"))
            .order_by("-last_added")
        )

    def get_shelf_books(self) -> models.QuerySet[Book]:
        """Get the books this club has actually picked, for the club's book shelf.

        Unlike `get_all_books`, books that were only suggested in a poll are left out. A book is on
        the shelf when it:
        - has been the club's current book (this covers every finalized poll winner),
        - has a rating from a member of this club, or
        - won a poll that closed after the latest current-book change and hasn't been finalized yet.

        Returns:
            QuerySet of Book objects, the pending poll winner first, then most recently read first.
        """
        history_book_ids = self.current_book_history.values_list("book_id", flat=True)
        rated_book_ids = self.ratings.filter(rating__isnull=False).values_list("book_id", flat=True)
        book_filter = Q(id__in=history_book_ids) | Q(id__in=rated_book_ids)
        if self.current_book_id:
            book_filter |= Q(id=self.current_book_id)

        pending_winner_id = self._get_pending_poll_winner_book_id()
        if pending_winner_id:
            book_filter |= Q(id=pending_winner_id)

        last_read = Coalesce(
            models.Max("book_club_history__set_at", filter=Q(book_club_history__book_club=self)),
            models.Max("book_club_ratings__created_at", filter=Q(book_club_ratings__book_club=self)),
        )
        return (
            Book.objects.filter(book_filter)
            .annotate(last_read=last_read)
            .order_by(F("last_read").desc(nulls_first=True), "title")
        )

    def _get_pending_poll_winner_book_id(self) -> UUID | None:
        """Get the winning book of the newest closed poll that hasn't been made the current book yet.

        Only polls that closed after the latest current-book change count, so a poll that the club
        moved on from without finalizing doesn't bring its winner back.

        Returns:
            The winning book's ID, or None when no closed poll is waiting to be finalized.
        """
        latest_change = self.current_book_history.aggregate(latest=models.Max("set_at"))["latest"]
        pending_polls = BookClubPoll.objects.filter(
            book_club=self,
            status=BookClubPoll.Status.CLOSED,
            current_book_selections__isnull=True,
        )
        if latest_change:
            pending_polls = pending_polls.filter(poll_closes_at__gt=latest_change)
        poll = pending_polls.with_options().order_by("-poll_closes_at").first()
        if poll is None:
            return None
        winner = poll.calculate_winner()
        return winner.book_id if winner else None

    def get_detail_context(self, request: HttpRequest, membership: BookClubMembership) -> dict:  # noqa: PLR0915, C901, PLR0912
        """Gather all context data needed for the book club detail page.

        Args:
            request: The HTTP request
            membership: The user's membership in the book club

        Returns:
            Dictionary containing all template context variables
        """
        from core.forms import CurrentBookProgressForm, fit_rating_form_to, get_rating_form_class  # noqa: PLC0415

        book_club_with_config = BookClub.objects.with_configuration().with_current_book().get(id=self.id)
        members_data = self.get_members_data()
        config = book_club_with_config.get_configuration()
        active_poll = BookClubPoll.objects.get_visible_poll_for_book_club(self, request.user)

        # Get visible polls where user hasn't voted yet (for action items)
        # This matches the dashboard logic in home.py
        user_votes_subquery = BookClubPollVote.objects.filter(
            poll=OuterRef("pk"),
            user=request.user,
        )
        now = timezone.now()
        active_polls = [
            poll
            for poll in (
                BookClubPoll.objects.filter(
                    book_club=self,
                    status__in=[BookClubPoll.Status.DRAFT, BookClubPoll.Status.ACTIVE],
                )
                .annotate(
                    user_has_voted=Exists(user_votes_subquery),
                    has_started=Case(
                        When(poll_opens_at__lte=now, then=Value(value=True)),
                        When(status=BookClubPoll.Status.ACTIVE, then=Value(value=True)),
                        default=Value(value=False),
                        output_field=BooleanField(),
                    ),
                )
                .with_options()
                .order_by("poll_closes_at")
            )
            if poll.has_started or poll.is_poll_suggester(request.user) or self.can_user_manage_polls(request.user)  # type: ignore[arg-type]
        ]

        # Annotate each poll with whether the user can suggest (for template display)
        for poll in active_polls:
            poll.user_can_suggest = poll.is_poll_suggester(request.user)  # type: ignore[attr-defined, arg-type]

        current_book = book_club_with_config.current_book

        # Get most recent closed poll (last 24 hours, excluding canceled)
        most_recent_closed_poll = (
            BookClubPoll.objects.filter(book_club=self, status=BookClubPoll.Status.CLOSED)
            .recently_closed(hours=24)
            .with_options()
            .order_by("-poll_closes_at")
            .first()
        )

        # Get upcoming meetings
        upcoming_meetings = (
            Meeting.objects.filter(book_club=self)
            .upcoming()
            .select_related(
                "book",
                "in_charge_user",
            )
        )

        # Get meeting and rating for current book (sync operations)
        current_book_meeting = None
        user_rating = None
        user_progress = None
        current_book_rating_count = 0
        if current_book:
            # Get the meeting for the current book (using sync query)
            upcoming_meeting = (
                Meeting.objects.filter(
                    book_club=self,
                    book=current_book,
                    meeting_at__gte=timezone.now(),
                )
                .order_by("meeting_at")
                .first()
            )

            if upcoming_meeting:
                current_book_meeting = upcoming_meeting
            else:
                # Fall back to the most recent past meeting
                current_book_meeting = (
                    Meeting.objects.filter(
                        book_club=self,
                        book=current_book,
                    )
                    .order_by("-meeting_at")
                    .first()
                )

            # Get user's rating for the current book (only if they have a rating value)
            try:
                rating_obj = BookClubRating.objects.get(
                    book_club=self,
                    book=current_book,
                    rated_by_user=request.user,
                )
                # Only set user_rating if there's an actual rating value
                if rating_obj.rating is not None:
                    user_rating = rating_obj
                user_progress = rating_obj.reading_progress
            except BookClubRating.DoesNotExist:
                user_rating = None

            # Count how many users have rated this book (with actual rating values)
            current_book_rating_count = BookClubRating.objects.filter(
                book_club=self,
                book=current_book,
                rating__isnull=False,
            ).count()

        # Initialize the rating form on the member's scale: their personal scale if they picked one,
        # else the scale of their existing rating (preserves its original context), else the club's.
        rating_scale_type = config.rating_scale_type if config else BookClubConfiguration.RatingScaleType.FIVE_STAR
        user_rating_scale = request.user.get_rating_scale_for(book_club_with_config, user_rating)  # type: ignore[union-attr]
        user_rating_scale_type = user_rating_scale.kind
        form_class = get_rating_form_class(user_rating_scale)
        # Prefill only a rating made on this same scale; a rating on another scale or older words is
        # shown as a note on the card instead of a wrong pick in the form.
        user_rating_on_other_scale = user_rating is not None and not user_rating_scale.matches(user_rating)
        initial_rating = user_rating.rating if user_rating and not user_rating_on_other_scale else None
        if initial_rating is not None and user_rating_scale.is_custom:
            initial_rating = int(initial_rating)
        # The card saves on tap and has its own Clear, so leave the browser's required check off.
        rate_form = form_class(initial={"rating": initial_rating}, use_required_attribute=False)
        fit_rating_form_to(rate_form, request.user)  # type: ignore[arg-type]
        progress_form = CurrentBookProgressForm(initial={"progress": user_progress})

        # Get reading history with ratings
        reading_history = self.get_reading_history()

        # Get granular permission flags based on role (not Django permissions, to avoid superuser bypass)
        # Admin-only: member management and club settings
        can_manage_members = membership.is_admin
        can_manage_club_settings = membership.is_admin
        # Manager+Admin: polls, meetings, current book
        can_manage_polls = membership.is_admin or membership.is_manager
        can_manage_meetings = membership.is_admin or membership.is_manager
        can_set_current_book = membership.is_admin or membership.is_manager
        # The header's Settings button: plain members get the rules card on Overview instead
        can_open_club_settings = membership.is_admin or membership.is_manager

        # Get available books for override (from past polls) - for users who can set current book
        available_books = self.get_available_books_for_override() if can_set_current_book else []

        # Get recent activities for this book club
        # Only member moments, with repeats merged; the full log is on the activity page
        recent_activities = recent_member_activity(self, MAX_RECENT_ACTIVITIES)

        # Get rotation data if enabled
        active_rotation = None
        in_rotation_members = []
        out_of_rotation_members = []
        if config and config.rotation_enabled:
            active_rotation = self.get_active_rotation()
            if active_rotation:
                in_rotation_members = list(active_rotation.get_in_rotation_members())
                out_of_rotation_members = list(active_rotation.get_out_of_rotation_members())

        # Check if user has an unrated current book
        has_unrated_current_book = False
        if current_book and user_rating is None:
            has_unrated_current_book = True

        # Get the previous book that's still rateable (open history entry)
        previous_book = self.get_book_pending_rating_closure()
        previous_book_user_rating = None
        previous_book_rating_count = 0
        has_unrated_previous_book = False
        previous_book_meeting = None
        if previous_book:
            try:
                prev_rating_obj = BookClubRating.objects.get(
                    book_club=self,
                    book=previous_book,
                    rated_by_user=request.user,
                )
                if prev_rating_obj.rating is not None:
                    previous_book_user_rating = prev_rating_obj
            except BookClubRating.DoesNotExist:
                pass

            previous_book_rating_count = BookClubRating.objects.filter(
                book_club=self,
                book=previous_book,
                rating__isnull=False,
            ).count()

            if previous_book_user_rating is None:
                has_unrated_previous_book = True

            # Get upcoming meeting for the previous book
            previous_book_meeting = (
                Meeting.objects.filter(
                    book_club=self,
                    book=previous_book,
                    meeting_at__gte=timezone.now(),
                )
                .order_by("meeting_at")
                .first()
            )

        # Get open meeting proposals where user hasn't submitted availability
        user_availability_subquery = MeetingAvailability.objects.filter(
            proposal=OuterRef("pk"),
            user=request.user,
        )
        open_proposals = (
            MeetingProposal.objects.filter(
                book_club=self,
                status=MeetingProposal.Status.OPEN,
            )
            .annotate(user_has_responded=Exists(user_availability_subquery))
            .filter(user_has_responded=False)
            .order_by("-created_at")[:5]
        )

        # Calculate unranked books count for comparison badge
        rated_book_ids = set(
            BookClubRating.objects.filter(
                book_club=self,
                rated_by_user=request.user,
                rating__isnull=False,
            ).values_list("book_id", flat=True)
        )
        ranked_book_ids = set(
            BookRanking.objects.filter(
                user=request.user,
                book_club=self,
            ).values_list("book_id", flat=True)
        )
        unranked_books_count = len(rated_book_ids - ranked_book_ids)
        # The Overview's ranking and stats links stay hidden until someone in the club has rated a book
        club_has_ratings = BookClubRating.objects.filter(book_club=self, rating__isnull=False).exists()

        return {
            "book_club": self,
            "is_admin": membership.is_admin,  # Keep for backward compat, prefer granular permissions
            "can_manage_members": can_manage_members,
            "can_manage_polls": can_manage_polls,
            "can_manage_meetings": can_manage_meetings,
            "can_set_current_book": can_set_current_book,
            "can_manage_club_settings": can_manage_club_settings,
            "can_open_club_settings": can_open_club_settings,
            "members": members_data,
            "configuration": config,
            "active_poll": active_poll,
            "active_polls": active_polls,
            "current_book": current_book,
            "most_recent_closed_poll": most_recent_closed_poll,
            "upcoming_meetings": upcoming_meetings,
            "current_book_meeting": current_book_meeting,
            "user_rating": user_rating,
            "user_rating_scale_type": user_rating_scale_type,
            "user_rating_on_other_scale": user_rating_on_other_scale,
            "user_rating_scale_token": user_rating_scale.token,
            "current_book_rating_count": current_book_rating_count,
            "rate_form": rate_form,
            "user_progress": user_progress,
            "progress_form": progress_form,
            "reading_history": reading_history,
            "available_books": available_books,
            "recent_activities": recent_activities,
            "active_rotation": active_rotation,
            "in_rotation_members": in_rotation_members,
            "out_of_rotation_members": out_of_rotation_members,
            "rating_scale_type": rating_scale_type,
            "has_unrated_current_book": has_unrated_current_book,
            "previous_book": previous_book,
            "previous_book_user_rating": previous_book_user_rating,
            "previous_book_rating_count": previous_book_rating_count,
            "has_unrated_previous_book": has_unrated_previous_book,
            "previous_book_meeting": previous_book_meeting,
            "open_proposals": open_proposals,
            "unranked_books_count": unranked_books_count,
            "club_has_ratings": club_has_ratings,
            "book_pending_rating_closure": previous_book,
        }

    def _get_suggester_books_mapping(self) -> dict:
        """Get mapping of suggester user IDs to the book IDs they suggested.

        Traces through the poll that selected each book to find who suggested it,
        or uses the direct suggested_by_user field for books without polls.

        Returns:
            Dictionary mapping user ID to set of book IDs they suggested.
        """
        suggester_books: dict = {}

        # Get suggesters from polls
        poll_history = self.current_book_history.filter(
            closed_at__isnull=False,
            set_from_poll__isnull=False,
        ).values("book_id", "set_from_poll_id")

        poll_book_pairs = [(h["set_from_poll_id"], h["book_id"]) for h in poll_history]

        if poll_book_pairs:
            poll_book_filter = Q()
            for poll_id, book_id in poll_book_pairs:
                poll_book_filter |= Q(poll_id=poll_id, book_id=book_id)

            suggester_books_qs = (
                BookClubPollOption.objects.filter(poll_book_filter, added_by_user__isnull=False)
                .values("added_by_user", "book_id")
                .distinct()
            )

            for item in suggester_books_qs:
                suggester_id = item["added_by_user"]
                if suggester_id not in suggester_books:
                    suggester_books[suggester_id] = set()
                suggester_books[suggester_id].add(item["book_id"])

        # Get suggesters from direct suggested_by_user field (for books without polls)
        direct_suggesters = self.current_book_history.filter(
            closed_at__isnull=False,
            set_from_poll__isnull=True,
            suggested_by_user__isnull=False,
        ).values("book_id", "suggested_by_user_id")

        for item in direct_suggesters:
            suggester_id = item["suggested_by_user_id"]
            if suggester_id not in suggester_books:
                suggester_books[suggester_id] = set()
            suggester_books[suggester_id].add(item["book_id"])

        return suggester_books

    def _get_average_rating_per_user(
        self,
        all_ratings: models.QuerySet[BookClubRating],
        current_scale: str,
    ) -> list[dict]:
        """Calculate average rating per user, normalized to current scale."""
        user_ratings: dict[UUID, list[float]] = defaultdict(list)
        for rating in all_ratings:
            normalized = rating.normalize_rating(current_scale)
            if normalized is not None:
                user_ratings[rating.rated_by_user_id].append(normalized)

        user_ids = list(user_ratings.keys())
        users_by_id = {u.id: u for u in User.objects.filter(id__in=user_ids)}

        result = [
            {
                "user": users_by_id[user_id],
                "average_rating": sum(normalized_ratings) / len(normalized_ratings),
                "books_rated": len(normalized_ratings),
            }
            for user_id, normalized_ratings in user_ratings.items()
            if user_id in users_by_id and normalized_ratings
        ]
        result.sort(key=lambda x: x["average_rating"], reverse=True)
        return result

    def _get_suggester_stats(
        self,
        all_ratings: models.QuerySet[BookClubRating],
        current_scale: str,
        total_members: int,
    ) -> tuple[list[dict], list[dict]]:
        """Calculate suggester rating and participation stats."""
        suggester_books = self._get_suggester_books_mapping()
        suggester_ids = list(suggester_books.keys())
        suggesters_by_id = {u.id: u for u in User.objects.filter(id__in=suggester_ids)}

        # Group ratings by book
        ratings_by_book: dict[UUID, list[BookClubRating]] = defaultdict(list)
        for rating in all_ratings:
            ratings_by_book[rating.book_id].append(rating)

        average_rating_per_suggester = []
        participation_per_suggester = []

        for suggester_id, book_ids in suggester_books.items():
            if suggester_id not in suggesters_by_id:
                continue

            suggester_normalized_ratings = []
            total_participation = 0
            for book_id in book_ids:
                book_ratings = ratings_by_book.get(book_id, [])
                total_participation += len(book_ratings)
                suggester_normalized_ratings.extend(
                    normalized
                    for rating in book_ratings
                    if (normalized := rating.normalize_rating(current_scale)) is not None
                )

            if suggester_normalized_ratings:
                average_rating_per_suggester.append(
                    {
                        "user": suggesters_by_id[suggester_id],
                        "average_rating": sum(suggester_normalized_ratings) / len(suggester_normalized_ratings),
                        "books_suggested": len(book_ids),
                    }
                )

            if total_members > 0 and book_ids:
                participation_rate = (total_participation / len(book_ids) / total_members) * 100
                participation_per_suggester.append(
                    {
                        "user": suggesters_by_id[suggester_id],
                        "participation_rate": participation_rate,
                        "books_suggested": len(book_ids),
                    }
                )

        average_rating_per_suggester.sort(key=lambda x: x["average_rating"], reverse=True)
        participation_per_suggester.sort(key=lambda x: x["participation_rate"], reverse=True)
        return average_rating_per_suggester, participation_per_suggester

    def get_club_stats(self) -> dict:
        """Compute club statistics for completed books.

        Stats are calculated only for COMPLETED books (those with closed_at set in history).
        Participation means the user read AND rated the book (rating is not null).
        Ratings are normalized to the club's current rating scale when calculating averages.

        Returns:
            Dictionary containing:
                - average_rating_per_user: List sorted by average rating descending
                - average_rating_per_suggester: List sorted by average rating descending
                - participation_per_suggester: List sorted by participation rate descending
                - total_completed_books: Number of unique completed books
                - total_members: Current member count
        """
        completed_book_ids = set(
            self.current_book_history.filter(closed_at__isnull=False).values_list("book_id", flat=True).distinct()
        )

        total_completed_books = len(completed_book_ids)
        total_members = self.memberships.count()

        if total_completed_books == 0:
            return {
                "average_rating_per_user": [],
                "average_rating_per_suggester": [],
                "participation_per_suggester": [],
                "total_completed_books": 0,
                "total_members": total_members,
            }

        # Get current scale from configuration
        config = self.get_configuration()
        current_scale = config.rating_scale_type if config else BookClubConfiguration.RatingScaleType.FIVE_STAR

        # Fetch all ratings for completed books
        all_ratings = BookClubRating.objects.filter(
            book_club=self,
            book_id__in=completed_book_ids,
            rating__isnull=False,
        ).select_related("rated_by_user")

        average_rating_per_user = self._get_average_rating_per_user(all_ratings, current_scale)
        average_rating_per_suggester, participation_per_suggester = self._get_suggester_stats(
            all_ratings, current_scale, total_members
        )

        return {
            "average_rating_per_user": average_rating_per_user,
            "average_rating_per_suggester": average_rating_per_suggester,
            "participation_per_suggester": participation_per_suggester,
            "total_completed_books": total_completed_books,
            "total_members": total_members,
        }

    def get_wrapped(self, year: int, viewer: User | None = None) -> ClubWrapped:
        """Return this club's year in review (PageGoblin Wrapped, #288).

        Args:
            year: The calendar year to recap.
            viewer: The member viewing it, for their personal slide and highlights.
        """
        return build_club_wrapped(self, year, viewer)

    def has_wrapped(self, year: int) -> bool:
        """Return True when the club finished at least one book in ``year`` (in the club's time zone)."""
        start, end = year_window(self, year)
        return self.current_book_history.filter(
            closed_at__isnull=False, closed_at__gte=start, closed_at__lt=end
        ).exists()

    def get_user_ranking_by_suggester(self, user: User) -> dict:
        """Build the viewer's personal ranking of completed books, grouped by suggester.

        Groups every completed book by who suggested it, then within each group
        orders books by the viewer's own rating (descending), tie-broken by the
        viewer's pairwise ranking position. Suggesters are ordered by the
        viewer's average rating of their picks, descending.

        Args:
            user: The viewer whose ratings and rankings should be used.

        Returns:
            Dictionary containing:
                - rating_max: The club's current rating scale maximum (5 or 10).
                - suggesters: List of dicts, each with "user", "average_rating",
                    "books_rated", and "books" (a list of dicts with "book",
                    "rating", "position"), ordered by average_rating descending.
        """
        completed_book_ids = set(
            self.current_book_history.filter(closed_at__isnull=False).values_list("book_id", flat=True).distinct()
        )

        config = self.get_configuration()
        current_scale = config.rating_scale_type if config else BookClubConfiguration.RatingScaleType.FIVE_STAR
        rating_max = 5 if current_scale == BookClubConfiguration.RatingScaleType.FIVE_STAR else 10

        if not completed_book_ids:
            return {"rating_max": rating_max, "suggesters": []}

        suggester_books = self._get_suggester_books_mapping()

        all_suggested_ids: set[UUID] = set()
        suggester_completed_books: dict[UUID, set[UUID]] = {}
        for suggester_id, book_ids in suggester_books.items():
            completed_ids = book_ids & completed_book_ids
            if completed_ids:
                suggester_completed_books[suggester_id] = completed_ids
                all_suggested_ids |= completed_ids

        if not all_suggested_ids:
            return {"rating_max": rating_max, "suggesters": []}

        books_by_id = Book.objects.in_bulk(all_suggested_ids)
        users_by_id = User.objects.in_bulk(suggester_completed_books.keys())

        ratings_by_book_id = {
            rating.book_id: rating.normalize_rating(current_scale)
            for rating in BookClubRating.objects.filter(
                book_club=self, rated_by_user=user, book_id__in=all_suggested_ids
            )
        }
        positions_by_book_id = dict(
            BookRanking.objects.filter(user=user, book_club=self, book_id__in=all_suggested_ids).values_list(
                "book_id", "position"
            )
        )

        suggesters = []
        for suggester_id, book_ids in suggester_completed_books.items():
            suggester_user = users_by_id.get(suggester_id)
            if suggester_user is None:
                continue

            books = []
            for book_id in book_ids:
                book = books_by_id.get(book_id)
                if book is None:
                    continue
                books.append(
                    {
                        "book": book,
                        "rating": ratings_by_book_id.get(book_id),
                        "position": positions_by_book_id.get(book_id),
                    }
                )

            books.sort(
                key=lambda entry: (
                    entry["rating"] is None,
                    -(entry["rating"] or 0),
                    entry["position"] is None,
                    entry["position"] or 0,
                    entry["book"].title,
                )
            )

            rated_values = [entry["rating"] for entry in books if entry["rating"] is not None]
            average_rating = sum(rated_values) / len(rated_values) if rated_values else None

            suggesters.append(
                {
                    "user": suggester_user,
                    "average_rating": average_rating,
                    "books_rated": len(rated_values),
                    "books": books,
                }
            )

        suggesters.sort(
            key=lambda entry: (
                entry["average_rating"] is None,
                -(entry["average_rating"] or 0),
                entry["user"].username,
            )
        )

        return {"rating_max": rating_max, "suggesters": suggesters}

    def has_promised_current_book(self, user: User) -> bool:
        """Check if a user has promised to finish this club's current book.

        Args:
            user: The user to check.

        Returns:
            True if the club has a current book and the user promised to finish it.
        """
        if not self.current_book:
            return False
        return CurrentBookPromise.objects.filter(book_club=self, book=self.current_book, user=user).exists()

    def can_user_vote_with_promise(self, user: User) -> bool:
        """Check if a promise to finish the current book is what stands between a user and voting.

        Args:
            user: The user to check.

        Returns:
            True if the user can't vote now but could after promising to finish the current book.
        """
        if not self.current_book or self.can_user_vote(user)[0]:
            return False
        return self.can_user_vote(user, assume_promise=True)[0]

    def get_promise_backing_vote(self, user: User) -> CurrentBookPromise | None:
        """Get the promise a user's eligibility to vote rests on, if any.

        Args:
            user: The member about to vote.

        Returns:
            The user's promise to finish the current book when they could not vote without it, else None.
        """
        if not self.current_book or self.can_user_vote(user, ignore_promise=True)[0]:
            return None
        return CurrentBookPromise.objects.filter(book_club=self, book=self.current_book, user=user).first()

    def promise_to_finish_current_book(self, user: User) -> CurrentBookPromise:
        """Record a user's promise to finish this club's current book.

        Args:
            user: The member making the promise.

        Returns:
            The promise, existing or new.

        Raises:
            ValueError: If the club has no current book.
        """
        if not self.current_book:
            msg = "This book club has no current book to promise to finish."
            raise ValueError(msg)
        promise, _ = CurrentBookPromise.objects.get_or_create(book_club=self, book=self.current_book, user=user)
        return promise

    def can_user_vote(  # noqa: C901, PLR0911, PLR0912, PLR0915
        self, user: User, *, assume_promise: bool = False, ignore_promise: bool = False
    ) -> tuple[bool, str]:
        """Check if a user is eligible to vote based on voting permission configuration.

        A promise to finish the current book (see CurrentBookPromise) stands in for a rating of the
        current book wherever the rules require one. It never changes any other rule.

        Args:
            user: The user to check voting eligibility for.
            assume_promise: Treat the user as having promised to finish the current book. Used to ask
                "would a promise let this member vote?" before they have made one.
            ignore_promise: Leave out any promise the user made. Used to ask "does this member's vote
                rest on their promise?".

        Returns:
            Tuple of (can_vote, reason) where can_vote is True if eligible,
            and reason explains the eligibility status.
        """
        # User must be a member to vote
        if not self.is_member(user):
            return (False, "You must be a member of this book club to vote.")

        config = self.get_configuration()
        if not config:
            # No configuration exists, allow voting by default
            return (True, "")

        # Check if user is in bad standing and voting is restricted
        if config.restrict_voting_bad_standing:
            try:
                membership = self.memberships.get(user=user)
                if membership.status == BookClubMembership.Status.BAD:
                    return (False, "You cannot vote while in bad standing.")
            except BookClubMembership.DoesNotExist:
                # User is not a member, already handled above
                pass

        # Free voting - everyone can vote
        if config.voting_permission_type == BookClubConfiguration.VotingPermissionType.FREE:
            return (True, "")

        def promised() -> bool:
            return assume_promise or (not ignore_promise and self.has_promised_current_book(user))

        # Must have rated current book
        if config.voting_permission_type == BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK:
            if not self.current_book:
                # No current book set, allow voting
                return (True, "")

            # Check if user has rated the current book (indicating they've read it), or promised to finish it
            has_rated = BookClubRating.objects.filter(
                book_club=self, book=self.current_book, rated_by_user=user
            ).exists()

            if has_rated or promised():
                return (True, "")
            return (
                False,
                f"You must rate '{self.current_book.title}' before voting.",
            )

        # Must have rated X of Y most recent books
        if config.voting_permission_type == BookClubConfiguration.VotingPermissionType.READ_X_OF_Y:
            if config.voting_permission_x is None or config.voting_permission_y is None:
                # Configuration error, allow voting by default
                return (True, "")

            # Get Y most recent books (from reading history + current book)
            recent_books = []

            # Add current book if exists
            if self.current_book:
                recent_books.append(self.current_book)

            # Add books from reading history
            reading_history = self.get_reading_history()
            history_limit = config.voting_permission_y - len(recent_books)
            recent_books.extend([entry["book"] for entry in reading_history[:history_limit]])

            if not recent_books:
                # No books yet, allow voting
                return (True, "")

            # Calculate required books to rate
            # If there are fewer than Y books, apply the fraction (X/Y) to the available books
            actual_books_count = len(recent_books)
            if actual_books_count < config.voting_permission_y:
                # Calculate proportional requirement: floor((X/Y) * actual_books_count)
                required_books = int((config.voting_permission_x / config.voting_permission_y) * actual_books_count)
            else:
                required_books = config.voting_permission_x

            # Count how many of the recent books the user has rated
            book_ids = [book.id for book in recent_books]
            # Historical ratings (added after a book closed) don't count, so they can't be used to gain eligibility
            books_rated = BookClubRating.objects.filter(
                book_club=self,
                book_id__in=book_ids,
                rated_by_user=user,
                is_historical=False,
            ).count()

            if books_rated >= required_books:
                return (True, "")
            return (
                False,
                (
                    f"You must have rated at least {required_books} of the {actual_books_count} "
                    f"most recent books to vote. You've rated {books_rated}."
                ),
            )

        # Must have rated current book AND X of Y most recent books
        if config.voting_permission_type == BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y:
            if config.voting_permission_x is None or config.voting_permission_y is None:
                return (True, "")  # Config error, allow by default

            # First check: Must have rated current book (mandatory)
            if not self.current_book:
                return (True, "")  # No current book, allow

            has_rated_current = BookClubRating.objects.filter(
                book_club=self, book=self.current_book, rated_by_user=user
            ).exists()
            # A promise to finish the current book stands in for its rating, here and in the count below
            promised_current = not has_rated_current and promised()

            if not has_rated_current and not promised_current:
                return (False, f"You must rate '{self.current_book.title}' before voting.")

            # Second check: Must have rated X of Y most recent books (including current)
            recent_books = []
            if self.current_book:
                recent_books.append(self.current_book)

            reading_history = self.get_reading_history()
            history_limit = config.voting_permission_y - len(recent_books)
            recent_books.extend([entry["book"] for entry in reading_history[:history_limit]])

            # Calculate proportional requirement
            actual_books_count = len(recent_books)
            if actual_books_count < config.voting_permission_y:
                required_books = int((config.voting_permission_x / config.voting_permission_y) * actual_books_count)
            else:
                required_books = config.voting_permission_x

            # Count rated books
            book_ids = [book.id for book in recent_books]
            # Historical ratings (added after a book closed) don't count, so they can't be used to gain eligibility
            books_rated = BookClubRating.objects.filter(
                book_club=self, book_id__in=book_ids, rated_by_user=user, is_historical=False
            ).count()
            if promised_current:
                books_rated += 1

            if books_rated >= required_books:
                return (True, "")

            return (
                False,
                (
                    f"You must have rated '{self.current_book.title}' AND at least {required_books} of the "
                    f"{actual_books_count} most recent books to vote. You've rated {books_rated}."
                ),
            )

        # Unknown permission type, allow voting by default
        return (True, "")

    def can_user_suggest(self, user: User) -> tuple[bool, str]:  # noqa: C901, PLR0911, PLR0912, PLR0915
        """Check if a user is eligible to suggest books based on suggester permission configuration.

        Args:
            user: The user to check suggestion eligibility for.

        Returns:
            Tuple of (can_suggest, reason) where can_suggest is True if eligible,
            and reason explains the eligibility status.
        """
        # User must be a member to suggest
        if not self.is_member(user):
            return (False, "You must be a member of this book club to suggest books.")

        config = self.get_configuration()
        if not config:
            # No configuration exists, allow suggesting by default
            return (True, "")

        # Check if user is in bad standing and suggesting is restricted
        if config.restrict_suggesting_bad_standing:
            try:
                membership = self.memberships.get(user=user)
                if membership.status == BookClubMembership.Status.BAD:
                    return (False, "You cannot suggest books while in bad standing.")
            except BookClubMembership.DoesNotExist:
                # User is not a member, already handled above
                pass

        # Free suggesting - everyone can suggest
        if config.suggestor_permission_type == BookClubConfiguration.SuggesterPermissionType.FREE:
            return (True, "")

        # Must have rated current book
        if config.suggestor_permission_type == BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK:
            if not self.current_book:
                # No current book set, allow suggesting
                return (True, "")

            # Check if user has rated the current book (indicating they've read it)
            has_rated = BookClubRating.objects.filter(
                book_club=self, book=self.current_book, rated_by_user=user
            ).exists()

            if has_rated:
                return (True, "")
            return (
                False,
                f"You must rate '{self.current_book.title}' before suggesting books.",
            )

        # Must have rated X of Y most recent books
        if config.suggestor_permission_type == BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y:
            if config.suggestor_permission_x is None or config.suggestor_permission_y is None:
                # Configuration error, allow suggesting by default
                return (True, "")

            # Get Y most recent books (from reading history + current book)
            recent_books = []

            # Add current book if exists
            if self.current_book:
                recent_books.append(self.current_book)

            # Add books from reading history
            reading_history = self.get_reading_history()
            history_limit = config.suggestor_permission_y - len(recent_books)
            recent_books.extend([entry["book"] for entry in reading_history[:history_limit]])

            if not recent_books:
                # No books yet, allow suggesting
                return (True, "")

            # Calculate required books to rate
            # If there are fewer than Y books, apply the fraction (X/Y) to the available books
            actual_books_count = len(recent_books)
            if actual_books_count < config.suggestor_permission_y:
                # Calculate proportional requirement: floor((X/Y) * actual_books_count)
                required_books = int(
                    (config.suggestor_permission_x / config.suggestor_permission_y) * actual_books_count
                )
            else:
                required_books = config.suggestor_permission_x

            # Count how many of the recent books the user has rated
            book_ids = [book.id for book in recent_books]
            # Historical ratings (added after a book closed) don't count, so they can't be used to gain eligibility
            books_rated = BookClubRating.objects.filter(
                book_club=self,
                book_id__in=book_ids,
                rated_by_user=user,
                is_historical=False,
            ).count()

            if books_rated >= required_books:
                return (True, "")
            return (
                False,
                (
                    f"You must have rated at least {required_books} of the {actual_books_count} "
                    f"most recent books to suggest. You've rated {books_rated}."
                ),
            )

        # Must have rated current book AND X of Y most recent books
        if config.suggestor_permission_type == BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y:
            if config.suggestor_permission_x is None or config.suggestor_permission_y is None:
                return (True, "")  # Config error, allow by default

            # First check: Must have rated current book (mandatory)
            if not self.current_book:
                return (True, "")  # No current book, allow

            has_rated_current = BookClubRating.objects.filter(
                book_club=self, book=self.current_book, rated_by_user=user
            ).exists()

            if not has_rated_current:
                return (False, f"You must rate '{self.current_book.title}' before suggesting books.")

            # Second check: Must have rated X of Y most recent books (including current)
            recent_books = []
            if self.current_book:
                recent_books.append(self.current_book)

            reading_history = self.get_reading_history()
            history_limit = config.suggestor_permission_y - len(recent_books)
            recent_books.extend([entry["book"] for entry in reading_history[:history_limit]])

            # Calculate proportional requirement
            actual_books_count = len(recent_books)
            if actual_books_count < config.suggestor_permission_y:
                required_books = int(
                    (config.suggestor_permission_x / config.suggestor_permission_y) * actual_books_count
                )
            else:
                required_books = config.suggestor_permission_x

            # Count rated books
            book_ids = [book.id for book in recent_books]
            # Historical ratings (added after a book closed) don't count, so they can't be used to gain eligibility
            books_rated = BookClubRating.objects.filter(
                book_club=self, book_id__in=book_ids, rated_by_user=user, is_historical=False
            ).count()

            if books_rated >= required_books:
                return (True, "")

            return (
                False,
                (
                    f"You must have rated '{self.current_book.title}' AND at least {required_books} of the "
                    f"{actual_books_count} most recent books to suggest. You've rated {books_rated}."
                ),
            )

        # Unknown permission type, allow suggesting by default
        return (True, "")

    def is_rotation_enabled(self) -> bool:
        """Check if the rotation feature is enabled for this book club.

        Returns:
            True if rotation feature is enabled, False otherwise.
        """
        config = self.get_configuration()
        return config.rotation_enabled if config else False

    def get_active_rotation(self) -> BookClubRotation | None:
        """Get the active rotation for this book club.

        Returns:
            The active rotation if one exists, None otherwise.
        """
        try:
            return self.rotations.get(is_active=True)
        except BookClubRotation.DoesNotExist:
            return None

    def is_user_eligible_for_rotation(self, user: User) -> bool:
        """Check if a user is eligible based on rotation status.

        Returns True if rotation is not enabled, no active rotation exists,
        or the user is currently in the active rotation.

        Args:
            user: The user to check.

        Returns:
            True if user passes rotation eligibility, False otherwise.
        """
        if not self.is_rotation_enabled():
            return True
        active_rotation = self.get_active_rotation()
        if not active_rotation:
            return True
        membership = self.memberships.filter(user=user).first()
        if not membership:
            return False
        return membership.is_in_rotation(active_rotation)

    def start_rotation(self, started_by: User) -> BookClubRotation:
        """Create a new rotation with all current members.

        Args:
            started_by: The admin user starting the rotation.

        Returns:
            The created BookClubRotation instance.

        Raises:
            PermissionError: If started_by is not an admin of this book club.
            ValueError: If an active rotation already exists.
        """
        if not self.is_admin(started_by):
            msg = f"{started_by.username} is not an admin of this book club."
            raise PermissionError(msg)

        # Check if there's already an active rotation
        if self.get_active_rotation():
            msg = "An active rotation already exists for this book club."
            raise ValueError(msg)

        with transaction.atomic():
            # Determine the next rotation number
            last_rotation = self.rotations.order_by("-rotation_number").first()
            next_rotation_number = (last_rotation.rotation_number + 1) if last_rotation else 1

            # Create the new rotation
            rotation = BookClubRotation.objects.create(
                book_club=self,
                rotation_number=next_rotation_number,
                started_by=started_by,
                is_active=True,
            )

            # Add all current members to the rotation
            current_memberships = self.memberships.all()
            for membership in current_memberships:
                BookClubRotationMembership.objects.create(
                    rotation=rotation,
                    membership=membership,
                    is_in_rotation=True,
                )

            # Create history entry
            BookClubRotationHistory.objects.create(
                rotation=rotation,
                action_type=BookClubRotationHistory.ActionType.ROTATION_STARTED,
                performed_by=started_by,
            )

            # Log activity
            action.send(
                started_by,
                verb="started rotation",
                target=rotation,
                action_object=self,
            )

        return rotation

    def reset_rotation(self, performed_by: User) -> BookClubRotation:
        """End the current rotation and start a new one with all current members.

        Args:
            performed_by: The admin user resetting the rotation.

        Returns:
            The newly created BookClubRotation instance.

        Raises:
            PermissionError: If performed_by is not an admin of this book club.
            ValueError: If no active rotation exists to reset.
        """
        if not self.is_admin(performed_by):
            msg = f"{performed_by.username} is not an admin of this book club."
            raise PermissionError(msg)

        active_rotation = self.get_active_rotation()
        if not active_rotation:
            msg = "No active rotation exists to reset."
            raise ValueError(msg)

        with transaction.atomic():
            # End the current rotation
            active_rotation.end_rotation(ended_by=performed_by)

            # Create history entry for the reset action
            BookClubRotationHistory.objects.create(
                rotation=active_rotation,
                action_type=BookClubRotationHistory.ActionType.ROTATION_RESET,
                performed_by=performed_by,
            )

            # Start a new rotation
            new_rotation = self.start_rotation(started_by=performed_by)

            # Log activity
            action.send(
                performed_by,
                verb="reset rotation",
                target=new_rotation,
                action_object=self,
            )

        return new_rotation


class BookClubCurrentBookHistory(models.Model):
    """History of current book changes for a book club."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="current_book_history",
    )
    book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="book_club_history",
    )
    set_by_user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="book_club_book_changes",
    )
    set_from_poll = models.ForeignKey(
        "BookClubPoll",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="current_book_selections",
    )
    suggested_by_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="book_suggestions",
        help_text="User who suggested this book (for books not selected via polls)",
    )
    set_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options."""

        ordering: ClassVar = ["-set_at"]
        verbose_name_plural = "Book club current book histories"

    def __str__(self) -> str:
        """Return string representation."""
        source = f"from poll {self.set_from_poll.id}" if self.set_from_poll else "manually"
        return f"{self.book_club.name} - {self.book.title} set {source} by {self.set_by_user.username}"


class BookClubRole(TimestampedModel):
    """A role within a specific book club that maps to a Django Group for permissions.

    Each role is scoped to a single book club and links to a Django Group that holds
    the actual permissions. This allows different book clubs to have independent role
    definitions while leveraging Django's built-in permission system.
    """

    class RoleType(models.TextChoices):
        """Standard role types with increasing permission levels."""

        MEMBER = "member", "Member"
        MANAGER = "manager", "Manager"
        ADMIN = "admin", "Admin"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="roles",
    )
    role_type = models.CharField(
        max_length=20,
        choices=RoleType.choices,
        default=RoleType.MEMBER,
    )
    group = models.OneToOneField(
        Group,
        on_delete=models.CASCADE,
        related_name="book_club_role",
        help_text="Django Group that holds the actual permissions for this role",
    )

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        unique_together: ClassVar = [["book_club", "role_type"]]
        ordering: ClassVar = ["book_club", "role_type"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.book_club.name} - {self.get_role_type_display()}"


class BookClubMembershipQuerySet(models.QuerySet):
    """Custom QuerySet for BookClubMembership."""

    def for_user(self, username: str) -> Self:
        """Filter memberships for a specific user by username.

        Args:
            username: The username to filter by.

        Returns:
            Filtered queryset of memberships for the user, ordered alphabetically by book club name (case-insensitive).
        """
        return self.filter(user__username=username).order_by(Lower("book_club__name"))

    def for_book_club(self, book_club: BookClub) -> Self:
        """Filter memberships for a specific book club with optimized queries.

        Args:
            book_club: The book club to filter by.

        Returns:
            Filtered queryset with related user data, ordered by admin status and username.
        """
        return (
            self.filter(book_club=book_club)
            .select_related("user", "role")
            .order_by(
                # Order admins first by checking role type
                models.Case(
                    models.When(role__role_type=BookClubRole.RoleType.ADMIN, then=0),
                    default=1,
                    output_field=models.IntegerField(),
                ),
                "user__username",
            )
        )

    def admins_only(self) -> Self:
        """Filter to only admin memberships.

        Returns:
            Filtered queryset of admin memberships.
        """
        return self.filter(role__role_type=BookClubRole.RoleType.ADMIN)

    def with_book_club(self) -> Self:
        """Add select_related for book_club to optimize queries.

        Returns:
            Queryset with book_club eagerly loaded.
        """
        return self.select_related("book_club")

    def with_status(self, status: str) -> Self:
        """Filter memberships by status.

        Args:
            status: The status to filter by (e.g., 'good', 'bad').

        Returns:
            Filtered queryset of memberships with the specified status.
        """
        return self.filter(status=status)

    def good_members(self) -> Self:
        """Filter to only members in good standing.

        Returns:
            Filtered queryset of members with good status.
        """
        return self.filter(status=BookClubMembership.Status.GOOD)

    def bad_members(self) -> Self:
        """Filter to only members in bad standing.

        Returns:
            Filtered queryset of members with bad status.
        """
        return self.filter(status=BookClubMembership.Status.BAD)

    def ordered_for_display(self) -> Self:
        """Order memberships by custom display order, then alphabetically.

        Returns:
            Queryset ordered by display_order (nulls last), then book club name.
        """
        return self.order_by(
            F("display_order").asc(nulls_last=True),
            Lower("book_club__name"),
        )


class BookClubMembershipManager(models.Manager["BookClubMembership"]):
    """Custom manager for BookClubMembership."""

    def get_queryset(self) -> BookClubMembershipQuerySet:
        """Return custom QuerySet."""
        return BookClubMembershipQuerySet(self.model, using=self._db)

    def for_user(self, username: str) -> BookClubMembershipQuerySet:
        """Get memberships for a specific user.

        Args:
            username: The username to filter by.

        Returns:
            Filtered queryset of memberships for the user.
        """
        return self.get_queryset().for_user(username)

    def for_book_club(self, book_club: BookClub) -> BookClubMembershipQuerySet:
        """Get memberships for a specific book club.

        Args:
            book_club: The book club to filter by.

        Returns:
            Filtered queryset with related user data.
        """
        return self.get_queryset().for_book_club(book_club)

    def ordered_for_display(self) -> BookClubMembershipQuerySet:
        """Get memberships ordered for display."""
        return self.get_queryset().ordered_for_display()

    def admins_only(self) -> BookClubMembershipQuerySet:
        """Filter to only admin memberships.

        Returns:
            Filtered queryset of admin memberships.
        """
        return self.get_queryset().admins_only()

    def get_admin_membership(self, username: str, book_club: BookClub) -> BookClubMembership:
        """Get admin membership or raise DoesNotExist.

        Args:
            username: The username to check.
            book_club: The book club to check.

        Returns:
            The admin membership.

        Raises:
            BookClubMembership.DoesNotExist: If user is not an admin of the book club.
        """
        return self.get(user__username=username, book_club=book_club, role__role_type=BookClubRole.RoleType.ADMIN)


class BookClubMembership(TimestampedModel):
    """Junction table linking users to book clubs."""

    class Status(models.TextChoices):
        """Membership status choices."""

        GOOD = "good", "Good Standing"
        BAD = "bad", "Bad Standing"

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
    role = models.ForeignKey(
        BookClubRole,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="memberships",
        help_text="Member's role in the book club",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.GOOD,
        help_text="Member's current standing in the book club",
    )
    display_order = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="User's custom display order for this book club on the dashboard. NULL = alphabetical.",
    )

    objects = BookClubMembershipManager()

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        unique_together: ClassVar = [["user", "book_club"]]
        ordering: ClassVar = [Lower("book_club__name")]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} - {self.book_club.name}"

    @property
    def can_manage(self) -> bool:
        """Check if this member can manage the book club.

        Uses django-guardian object-level permissions via group membership
        to determine if the member has the 'manage_book_club' permission.

        Returns:
            True if the member can manage the book club, False otherwise.
        """
        return self.user.has_perm("core.manage_book_club", self.book_club)

    @property
    def is_admin(self) -> bool:
        """Check if this member has the admin role.

        This checks the actual role assignment, not the effective permission.
        Use can_manage for permission enforcement (which includes superuser bypass).

        Returns:
            True if the member has the admin role, False otherwise.
        """
        return self.role is not None and self.role.role_type == BookClubRole.RoleType.ADMIN

    @property
    def is_manager(self) -> bool:
        """Check if this member has the manager role.

        Returns:
            True if the member has the manager role, False otherwise.
        """
        return self.role is not None and self.role.role_type == BookClubRole.RoleType.MANAGER

    @property
    def can_manage_polls(self) -> bool:
        """Check if this member can manage polls.

        Returns:
            True if the member has manage_polls permission, False otherwise.
        """
        return self.user.has_perm("core.manage_polls", self.book_club)

    @property
    def can_manage_meetings(self) -> bool:
        """Check if this member can manage meetings.

        Returns:
            True if the member has manage_meetings permission, False otherwise.
        """
        return self.user.has_perm("core.manage_meetings", self.book_club)

    @property
    def can_set_current_book(self) -> bool:
        """Check if this member can set the current book.

        Returns:
            True if the member has set_current_book permission, False otherwise.
        """
        return self.user.has_perm("core.set_current_book", self.book_club)

    @property
    def can_manage_members(self) -> bool:
        """Check if this member can manage other members.

        Returns:
            True if the member has manage_members permission, False otherwise.
        """
        return self.user.has_perm("core.manage_members", self.book_club)

    @property
    def can_manage_club_settings(self) -> bool:
        """Check if this member can manage club settings.

        Returns:
            True if the member has manage_club_settings permission, False otherwise.
        """
        return self.user.has_perm("core.manage_club_settings", self.book_club)

    def grant_admin(self, granted_by_user: User) -> bool:
        """Grant admin privileges to this member.

        Args:
            granted_by_user: The user who is granting admin privileges.

        Returns:
            True if admin was granted, False if already an admin.
        """
        if self.is_admin:
            return False

        self.role = self.book_club.get_role(BookClubRole.RoleType.ADMIN)
        self.save(update_fields=["role", "updated_at"])

        # Log activity
        action.send(
            granted_by_user,
            verb="promoted to admin",
            target=self.user,
            action_object=self.book_club,
        )

        # Send push notification about promotion
        notify_user(self.user, NotificationType.ROLE_PROMOTED_TO_ADMIN, {"book_club": self.book_club})

        return True

    def remove_admin(self, requesting_user: User) -> bool:  # noqa: ARG002
        """Remove admin privileges from this member.

        Args:
            requesting_user: The user requesting the removal (kept for API compatibility).

        Returns:
            True if admin was removed, False if not an admin.

        Raises:
            PermissionError: If this is the last admin in the book club.
        """
        if not self.is_admin:
            return False

        # Prevent removing the last admin
        admin_count = self.book_club.memberships.admins_only().count()
        if admin_count <= 1:
            msg = "Cannot remove admin status. You are the only admin."
            raise PermissionError(msg)

        self.role = self.book_club.get_role(BookClubRole.RoleType.MEMBER)
        self.save(update_fields=["role", "updated_at"])
        return True

    def set_role(self, role_type: str, changed_by_user: User) -> bool:
        """Change this member's role to the specified type.

        This is the generic method for role transitions. Use convenience methods
        (make_manager, make_admin, demote_to_member) for specific transitions.

        Args:
            role_type: The new role type (from BookClubRole.RoleType).
            changed_by_user: The user making the change.

        Returns:
            True if the role was changed, False if already that role.

        Raises:
            PermissionError: If demoting the last admin.
        """
        if self.role and self.role.role_type == role_type:
            return False

        # Prevent demoting the last admin
        if self.is_admin and role_type != BookClubRole.RoleType.ADMIN:
            admin_count = self.book_club.memberships.admins_only().count()
            if admin_count <= 1:
                msg = "Cannot change role. You are the only admin."
                raise PermissionError(msg)

        old_role_type = self.role.role_type if self.role else None
        self.role = self.book_club.get_role(role_type)
        self.save(update_fields=["role", "updated_at"])

        # Log activity with appropriate verb
        if role_type == BookClubRole.RoleType.ADMIN:
            verb = "promoted to admin"
        elif role_type == BookClubRole.RoleType.MANAGER:
            verb = "promoted to manager" if old_role_type == BookClubRole.RoleType.MEMBER else "changed to manager"
        else:
            verb = "demoted to member"

        action.send(
            changed_by_user,
            verb=verb,
            target=self.user,
            action_object=self.book_club,
        )

        # Send push notification about role change
        notification_type = self._get_role_change_notification_type(old_role_type, role_type)
        if notification_type:
            notify_user(self.user, notification_type, {"book_club": self.book_club})

        return True

    def _get_role_change_notification_type(
        self,
        old_role_type: str | None,
        new_role_type: str,
    ) -> NotificationType | None:
        """Determine the notification type for a role change.

        Args:
            old_role_type: The previous role type (or None if no previous role).
            new_role_type: The new role type.

        Returns:
            The appropriate NotificationType or None if no notification needed.
        """
        role_notification_map = {
            (None, BookClubRole.RoleType.ADMIN): NotificationType.ROLE_PROMOTED_TO_ADMIN,
            (None, BookClubRole.RoleType.MANAGER): NotificationType.ROLE_PROMOTED_TO_MANAGER,
            (BookClubRole.RoleType.MEMBER, BookClubRole.RoleType.ADMIN): NotificationType.ROLE_PROMOTED_TO_ADMIN,
            (BookClubRole.RoleType.MEMBER, BookClubRole.RoleType.MANAGER): NotificationType.ROLE_PROMOTED_TO_MANAGER,
            (BookClubRole.RoleType.MANAGER, BookClubRole.RoleType.ADMIN): NotificationType.ROLE_PROMOTED_TO_ADMIN,
            (BookClubRole.RoleType.MANAGER, BookClubRole.RoleType.MEMBER): NotificationType.ROLE_DEMOTED_FROM_MANAGER,
            (BookClubRole.RoleType.ADMIN, BookClubRole.RoleType.MANAGER): NotificationType.ROLE_DEMOTED_FROM_ADMIN,
            (BookClubRole.RoleType.ADMIN, BookClubRole.RoleType.MEMBER): NotificationType.ROLE_DEMOTED_FROM_ADMIN,
        }
        return role_notification_map.get((old_role_type, new_role_type))

    def make_manager(self, changed_by_user: User) -> bool:
        """Set this member's role to Manager.

        Args:
            changed_by_user: The user making the change.

        Returns:
            True if role was changed, False if already a manager.

        Raises:
            PermissionError: If this is the last admin being demoted.
        """
        return self.set_role(BookClubRole.RoleType.MANAGER, changed_by_user)

    def make_admin(self, changed_by_user: User) -> bool:
        """Set this member's role to Admin.

        Args:
            changed_by_user: The user making the change.

        Returns:
            True if role was changed, False if already an admin.
        """
        return self.set_role(BookClubRole.RoleType.ADMIN, changed_by_user)

    def demote_to_member(self, changed_by_user: User) -> bool:
        """Set this member's role to Member.

        Args:
            changed_by_user: The user making the change.

        Returns:
            True if role was changed, False if already a member.

        Raises:
            PermissionError: If this is the last admin being demoted.
        """
        return self.set_role(BookClubRole.RoleType.MEMBER, changed_by_user)

    def get_rotation_status(self, rotation: BookClubRotation | None = None) -> BookClubRotationMembership | None:
        """Get the rotation membership status for this member.

        Args:
            rotation: Optional specific rotation to check. If None, uses the active rotation.

        Returns:
            The BookClubRotationMembership object if it exists, None otherwise.
        """
        if rotation is None:
            rotation = self.book_club.get_active_rotation()
            if rotation is None:
                return None

        try:
            return self.rotation_memberships.get(rotation=rotation)
        except BookClubRotationMembership.DoesNotExist:
            return None

    def is_in_rotation(self, rotation: BookClubRotation | None = None) -> bool:
        """Check if this member is currently in the rotation.

        Args:
            rotation: Optional specific rotation to check. If None, uses the active rotation.

        Returns:
            True if the member is in the rotation, False otherwise.
        """
        rotation_status = self.get_rotation_status(rotation)
        return rotation_status.is_in_rotation if rotation_status else False

    def set_status(self, new_status: str, changed_by_user: User) -> bool:
        """Set the membership status and create history record.

        Args:
            new_status: The new status value (must be valid Status choice).
            changed_by_user: The user making the status change.

        Returns:
            True if status was changed, False if already at that status.

        Raises:
            ValueError: If new_status is not a valid choice.
        """
        # Validate status choice
        if new_status not in dict(self.Status.choices):
            msg = f"Invalid status: {new_status}"
            raise ValueError(msg)

        # Check if status is actually changing
        if self.status == new_status:
            return False

        old_status = self.status
        self.status = new_status
        self.save(update_fields=["status", "updated_at"])

        # Create status history record
        MembershipStatusHistory.objects.create(
            membership=self,
            old_status=old_status,
            new_status=new_status,
            changed_by=changed_by_user,
        )

        # Log activity
        action.send(
            changed_by_user,
            verb=f"set {self.get_status_display()} for",
            target=self.user,
            action_object=self.book_club,
        )

        # Send push notification about standing change
        notification_type = (
            NotificationType.STANDING_CHANGED_TO_BAD
            if new_status == self.Status.BAD
            else NotificationType.STANDING_CHANGED_TO_GOOD
        )
        notify_user(self.user, notification_type, {"book_club": self.book_club})

        return True

    def remove_from_book_club(self, removed_by_user: User) -> None:
        """Remove this member from the book club.

        Args:
            removed_by_user: The admin performing the removal.

        Raises:
            PermissionError: If trying to remove self or the last admin.
        """
        # Prevent self-removal
        if self.user == removed_by_user:
            msg = "You cannot remove yourself from the book club."
            raise PermissionError(msg)

        # Prevent removing the last admin
        if self.is_admin:
            admin_count = self.book_club.memberships.admins_only().count()
            if admin_count <= 1:
                msg = "Cannot remove the last admin. Promote another member to admin first."
                raise PermissionError(msg)

        # Log activity before deletion
        action.send(
            removed_by_user,
            verb="removed member",
            target=self.user,
            action_object=self.book_club,
        )

        # Send push notification to removed member (before deletion)
        notify_user(self.user, NotificationType.MEMBER_REMOVED, {"book_club": self.book_club})

        # Delete the membership
        self.delete()

    def leave_book_club(self) -> None:
        """Allow a member to leave the book club.

        Raises:
            PermissionError: If the member is the last admin.
        """
        if self.is_admin:
            admin_count = self.book_club.memberships.admins_only().count()
            if admin_count <= 1:
                msg = "Cannot leave the book club. You are the only admin."
                raise PermissionError(msg)

        # Log activity before deletion
        action.send(
            self.user,
            verb="left",
            target=self.book_club,
        )

        # Delete the membership
        self.delete()

    def can_vote(self) -> bool:
        """Check if this member can vote on polls.

        Returns:
            True if member is in good standing, False otherwise.
        """
        return self.status == self.Status.GOOD

    def can_suggest_books(self) -> bool:
        """Check if this member can suggest books for polls.

        Returns:
            True if member is in good standing, False otherwise.
        """
        return self.status == self.Status.GOOD


class MembershipStatusHistoryQuerySet(models.QuerySet["MembershipStatusHistory"]):
    """Custom QuerySet for MembershipStatusHistory."""

    def for_membership(self, membership: BookClubMembership) -> Self:
        """Filter status history for a specific membership.

        Args:
            membership: The membership to get history for.

        Returns:
            Filtered queryset ordered by most recent first.
        """
        return self.filter(membership=membership).order_by("-changed_at")


class MembershipStatusHistoryManager(models.Manager["MembershipStatusHistory"]):
    """Custom manager for MembershipStatusHistory."""

    def get_queryset(self) -> MembershipStatusHistoryQuerySet:
        """Return custom QuerySet."""
        return MembershipStatusHistoryQuerySet(self.model, using=self._db)

    def for_membership(self, membership: BookClubMembership) -> MembershipStatusHistoryQuerySet:
        """Get status history for a specific membership.

        Args:
            membership: The membership to get history for.

        Returns:
            Filtered queryset ordered by most recent first.
        """
        return self.get_queryset().for_membership(membership)


class MembershipStatusHistory(models.Model):
    """Tracks the history of membership status changes."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    membership = models.ForeignKey(
        BookClubMembership,
        on_delete=models.CASCADE,
        related_name="status_history",
    )
    old_status = models.CharField(
        max_length=20,
        help_text="Previous status before the change",
    )
    new_status = models.CharField(
        max_length=20,
        help_text="New status after the change",
    )
    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="membership_status_changes",
        help_text="User who made the status change",
    )
    changed_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When the status change occurred",
    )
    reason = models.TextField(
        blank=True,
        help_text="Optional reason for the status change",
    )

    objects = MembershipStatusHistoryManager()

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        verbose_name: ClassVar = "Membership Status History"
        verbose_name_plural: ClassVar = "Membership Status Histories"
        ordering: ClassVar = ["-changed_at"]
        indexes: ClassVar = [
            models.Index(fields=["membership", "-changed_at"]),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.membership.user.username}: {self.old_status} → {self.new_status}"


class BookClubConfigurationManager(ClubSettingsManagementMixin, models.Manager["BookClubConfiguration"]):
    """Manager for BookClubConfiguration."""


class BookClubConfiguration(TimestampedModel):
    """Book club configuration settings."""

    class VotingPermissionType(models.TextChoices):
        """Voting permission type choices."""

        FREE = "free", "Free Voting (All Members Can Vote)"
        READ_LAST_BOOK = "read_last_book", "Must Have Rated Current Book"
        READ_X_OF_Y = "read_x_of_y", "Must Have Rated X of Y Most Recent Books"
        CURRENT_AND_X_OF_Y = "current_and_x_of_y", "Current Book + X of Y Required"

    class PollSuggesterType(models.TextChoices):
        """Poll suggester type choices."""

        ADMIN_CONTROLLED = "admin_controlled", "Admin & Manager Controlled"
        ONE_PER_MEMBER = "one_per_member", "One Option Per Member"
        PICK_X = "pick_x", "Pick X Members"

    class SuggesterPermissionType(models.TextChoices):
        """Suggester permission type choices."""

        FREE = "free", "All Members Eligible"
        READ_LAST_BOOK = "read_last_book", "Must Have Rated Current Book"
        READ_X_OF_Y = "read_x_of_y", "Must Have Rated X of Y Most Recent Books"
        CURRENT_AND_X_OF_Y = "current_and_x_of_y", "Current Book + X of Y Required"

    class RatingScaleType(models.TextChoices):
        """Rating scale type choices."""

        FIVE_STAR = "five_star", "0-5 Star Rating"
        TEN_POINT = "ten_point", "0-10 Numeric Rating"

    book_club = models.OneToOneField(
        BookClub,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="configuration",
    )
    voting_permission_type = models.CharField(
        max_length=20,
        choices=VotingPermissionType.choices,
        default=VotingPermissionType.FREE,
        help_text="Determines who is eligible to vote in polls",
    )
    voting_permission_x = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Number of books required (for read_x_of_y type)",
    )
    voting_permission_y = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Out of last Y books (for read_x_of_y type)",
    )
    poll_suggestor_type = models.CharField(
        max_length=20,
        choices=PollSuggesterType.choices,
        default=PollSuggesterType.ADMIN_CONTROLLED,
        help_text="Determines who can add options to polls",
    )
    poll_suggestor_x = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Number of members who can suggest (for pick_x type)",
    )
    suggestor_permission_type = models.CharField(
        max_length=20,
        choices=SuggesterPermissionType.choices,
        default=SuggesterPermissionType.FREE,
        help_text="Determines reading requirements for suggesting books in polls",
    )
    suggestor_permission_x = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Number of books required (for read_x_of_y type)",
    )
    suggestor_permission_y = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Out of last Y books (for read_x_of_y type)",
    )
    rotation_enabled = models.BooleanField(
        default=False,
        help_text="Enable the book club rotation feature for tracking member rotation",
    )
    restrict_voting_bad_standing = models.BooleanField(
        default=False,
        help_text="Prevent members in bad standing from voting in polls",
    )
    restrict_suggesting_bad_standing = models.BooleanField(
        default=False,
        help_text="Prevent members in bad standing from suggesting books for polls",
    )
    rating_scale_type = models.CharField(
        max_length=20,
        choices=RatingScaleType.choices,
        default=RatingScaleType.FIVE_STAR,
        help_text="The rating scale to use for book ratings",
    )
    max_meeting_proposal_dates = models.PositiveIntegerField(
        default=30,
        validators=[MinValueValidator(1)],
        help_text="Maximum number of dates that can be selected in meeting proposals",
    )
    allow_suggestion_notes = models.BooleanField(
        default=False,
        help_text="Let members add a short note on why they suggested a book, shown to voters on the poll",
    )
    show_ratings_before_closed = models.BooleanField(
        default=False,
        help_text=(
            "When enabled, members can see others' ratings immediately after rating. "
            "When disabled, ratings are hidden until the book closes or meeting occurs."
        ),
    )

    objects = BookClubConfigurationManager()

    def __str__(self) -> str:
        """Return string representation."""
        return f"Config for {self.book_club.name}"

    def clean(self) -> None:
        """Validate configuration fields.

        Raises:
            ValidationError: If read_x_of_y type is selected but X or Y values are missing,
                           or if X is greater than Y, or if pick_x type is selected but X value is missing.
        """
        super().clean()
        if self.voting_permission_type == self.VotingPermissionType.READ_X_OF_Y:
            if self.voting_permission_x is None or self.voting_permission_y is None:
                msg = "Both X and Y values are required for 'Read X of Y' voting permission type."
                raise ValidationError(msg)
            if self.voting_permission_x > self.voting_permission_y:
                msg = "X (books read) cannot be greater than Y (total books)."
                raise ValidationError(msg)
        if self.poll_suggestor_type == self.PollSuggesterType.PICK_X and self.poll_suggestor_x is None:
            msg = "X value is required for 'Pick X Members' poll suggester type."
            raise ValidationError(msg)
        if self.suggestor_permission_type == self.SuggesterPermissionType.READ_X_OF_Y:
            if self.suggestor_permission_x is None or self.suggestor_permission_y is None:
                msg = "Both X and Y values are required for 'Read X of Y' suggester permission type."
                raise ValidationError(msg)
            if self.suggestor_permission_x > self.suggestor_permission_y:
                msg = "X (books read) cannot be greater than Y (total books)."
                raise ValidationError(msg)

    def get_voting_permission_description(self) -> str:
        """Get human-readable description of voting permission settings.

        Returns:
            String describing current voting permission configuration.
        """
        if self.voting_permission_type == self.VotingPermissionType.FREE:
            return "All members can vote freely"
        if self.voting_permission_type == self.VotingPermissionType.READ_LAST_BOOK:
            return "Must have rated the current book"
        if self.voting_permission_type == self.VotingPermissionType.READ_X_OF_Y:
            return f"Must have rated {self.voting_permission_x} of the {self.voting_permission_y} most recent books"
        if self.voting_permission_type == self.VotingPermissionType.CURRENT_AND_X_OF_Y:
            return (
                f"Must have rated the current book AND {self.voting_permission_x} of the "
                f"{self.voting_permission_y} most recent books (including current)"
            )
        return "Unknown voting permission type"

    def get_poll_suggester_description(self) -> str:
        """Get human-readable description of poll suggester settings.

        Returns:
            String describing current poll suggester configuration.
        """
        if self.poll_suggestor_type == self.PollSuggesterType.ADMIN_CONTROLLED:
            return "Only admins and managers can add book poll options"
        if self.poll_suggestor_type == self.PollSuggesterType.ONE_PER_MEMBER:
            return "Each member can add one book poll option"
        if self.poll_suggestor_type == self.PollSuggesterType.PICK_X:
            return f"{self.poll_suggestor_x} selected members can each add one book poll option"
        return "Unknown book poll suggester type"

    def suggester_eligibility_rules(self) -> list[str]:
        """List the rules a member must meet to be picked to suggest books, in plain words.

        Returns:
            One line per rule. Empty when every member of the club is eligible.
        """
        rules = []
        if self.rotation_enabled:
            rules.append("Currently in rotation")
        if self.restrict_suggesting_bad_standing:
            rules.append("Not in bad standing")
        if self.suggestor_permission_type != self.SuggesterPermissionType.FREE:
            rules.append(self.get_suggester_permission_description())
        return rules

    @staticmethod
    def _rated_x_of_y(x: int, y: int) -> str:
        """Say "X of the last Y books" in plain words."""
        return "the last book" if y == 1 else f"{x} of the last {y} books"

    def _rating_requirement(self, permission_type: str, x: int | None, y: int | None, *, promise: bool) -> str | None:
        """Say what a member must have rated, for the voting or suggesting rule, or None when nothing is needed.

        Mirrors BookClub.can_user_vote / can_user_suggest: a rule missing its X or Y lets everyone through,
        and a promise to finish the current book stands in for its rating only when voting.
        """
        current = "rate the current book (or promise to finish it)" if promise else "rate the current book"
        if permission_type == self.VotingPermissionType.READ_LAST_BOOK:
            return f"{current} first"
        if x is None or y is None:
            return None
        if permission_type == self.VotingPermissionType.READ_X_OF_Y:
            return f"you need ratings on {self._rated_x_of_y(x, y)}"
        if permission_type == self.VotingPermissionType.CURRENT_AND_X_OF_Y:
            return f"{current} and {self._rated_x_of_y(x, y)}, counting the current one"
        return None

    def member_rules(self) -> list[str]:
        """List the club's rules that members need, in plain words, for the "How this club works" card.

        Who can vote, who adds books to polls (and what it takes to suggest), rotation, bad standing
        limits and the rating scale. Rules that are switched off are left out.

        Returns:
            One short sentence per rule, in the order the card shows them.
        """
        rules = []
        voting = self._rating_requirement(
            self.voting_permission_type, self.voting_permission_x, self.voting_permission_y, promise=True
        )
        rules.append(f"To vote in a book poll, {voting}." if voting else "Every member can vote in book polls.")

        members_suggest = self.poll_suggestor_type != self.PollSuggesterType.ADMIN_CONTROLLED
        if self.poll_suggestor_type == self.PollSuggesterType.ONE_PER_MEMBER:
            rules.append("Each member can suggest one book for each poll.")
        elif self.poll_suggestor_type == self.PollSuggesterType.PICK_X:
            x = self.poll_suggestor_x
            picked = f"{x} member{'s' if x != 1 else ''}" if x else "members"
            rules.append(f"For each poll, admins pick {picked} to suggest books.")
        else:
            rules.append("Admins and managers add the books to each poll.")
        if members_suggest:
            suggesting = self._rating_requirement(
                self.suggestor_permission_type, self.suggestor_permission_x, self.suggestor_permission_y, promise=False
            )
            if suggesting:
                rules.append(f"To suggest a book, {suggesting}.")

        if self.rotation_enabled:
            rules.append("Members take turns: once your book is picked, you sit out until everyone has had a turn.")

        no_voting = self.restrict_voting_bad_standing
        no_suggesting = self.restrict_suggesting_bad_standing and members_suggest
        if no_voting or no_suggesting:
            limits = " or ".join(limit for limit, on in (("vote", no_voting), ("suggest books", no_suggesting)) if on)
            rules.append(f"Members in bad standing can't {limits}.")

        if self.rating_scale_type == self.RatingScaleType.TEN_POINT:
            rules.append("Books are rated from 0 to 10.")
        else:
            rules.append("Books are rated from 0.5 to 5 stars.")
        return rules

    def get_suggester_permission_description(self) -> str:
        """Get human-readable description of suggester permission settings.

        Returns:
            String describing current suggester permission configuration.
        """
        if self.suggestor_permission_type == self.SuggesterPermissionType.FREE:
            return "All members eligible to suggest books"
        if self.suggestor_permission_type == self.SuggesterPermissionType.READ_LAST_BOOK:
            return "Must have rated the current book"
        if self.suggestor_permission_type == self.SuggesterPermissionType.READ_X_OF_Y:
            return (
                f"Must have rated {self.suggestor_permission_x} of the {self.suggestor_permission_y} most recent books"
            )
        if self.suggestor_permission_type == self.SuggesterPermissionType.CURRENT_AND_X_OF_Y:
            return (
                f"Must have rated the current book AND {self.suggestor_permission_x} of the "
                f"{self.suggestor_permission_y} most recent books (including current)"
            )
        return "Unknown suggester permission type"

    def are_ratings_visible_for_book(self, book: Book) -> bool:
        """Check if ratings should be visible for a given book.

        When show_ratings_before_closed is True, visibility is handled by the view
        (ratings shown once user rates). When False, ratings are hidden until:
        - The book has closed_at set in history, OR
        - A meeting for the book has occurred

        Args:
            book: The book to check visibility for.

        Returns:
            True if ratings should be visible to all members.
        """
        if self.show_ratings_before_closed:
            return True  # Old behavior - let view handle user-rated logic

        # Check if book is closed
        if self.book_club.current_book_history.filter(
            book=book,
            closed_at__isnull=False,
        ).exists():
            return True

        # Check if meeting has occurred
        return self.book_club.meetings.filter(
            book=book,
            meeting_at__lt=timezone.now(),
        ).exists()

    VOTING_POLLS_FIELDS: ClassVar[tuple[str, ...]] = (
        "voting_permission_type",
        "voting_permission_x",
        "voting_permission_y",
        "poll_suggestor_type",
        "poll_suggestor_x",
        "restrict_voting_bad_standing",
        "restrict_suggesting_bad_standing",
        "allow_suggestion_notes",
        "suggestor_permission_type",
        "suggestor_permission_x",
        "suggestor_permission_y",
    )
    PREFERENCES_FIELDS: ClassVar[tuple[str, ...]] = (
        "rotation_enabled",
        "rating_scale_type",
        "show_ratings_before_closed",
    )

    def settings_values(self) -> dict[str, object]:
        """The voting, poll and preference settings as plain values, as the settings forms show them."""
        return {name: getattr(self, name) for name in (*self.VOTING_POLLS_FIELDS, *self.PREFERENCES_FIELDS)}

    def apply_voting_polls(self, cleaned_data: dict[str, Any]) -> None:
        """Save voting and poll settings from a valid VotingPollsConfigForm.

        X and Y only apply to the types that use them, so they're cleared for the others.
        """
        self.voting_permission_type = cleaned_data["voting_permission_type"]
        self.voting_permission_x = cleaned_data.get("voting_permission_x")
        self.voting_permission_y = cleaned_data.get("voting_permission_y")
        self.poll_suggestor_type = cleaned_data["poll_suggestor_type"]
        self.poll_suggestor_x = cleaned_data.get("poll_suggestor_x")
        self.restrict_voting_bad_standing = cleaned_data.get("restrict_voting_bad_standing", False)
        self.restrict_suggesting_bad_standing = cleaned_data.get("restrict_suggesting_bad_standing", False)
        self.allow_suggestion_notes = cleaned_data.get("allow_suggestion_notes", False)
        self.suggestor_permission_type = cleaned_data["suggestor_permission_type"]
        self.suggestor_permission_x = cleaned_data.get("suggestor_permission_x")
        self.suggestor_permission_y = cleaned_data.get("suggestor_permission_y")

        x_of_y_voting = [self.VotingPermissionType.READ_X_OF_Y, self.VotingPermissionType.CURRENT_AND_X_OF_Y]
        if self.voting_permission_type not in x_of_y_voting:
            self.voting_permission_x = None
            self.voting_permission_y = None
        if self.poll_suggestor_type != self.PollSuggesterType.PICK_X:
            self.poll_suggestor_x = None
        x_of_y_suggesting = [self.SuggesterPermissionType.READ_X_OF_Y, self.SuggesterPermissionType.CURRENT_AND_X_OF_Y]
        if self.suggestor_permission_type not in x_of_y_suggesting:
            self.suggestor_permission_x = None
            self.suggestor_permission_y = None
        self.save()

    def apply_preferences(self, cleaned_data: dict[str, Any], changed_by: User) -> None:
        """Save rotation, rating scale and rating visibility from a valid PreferencesConfigForm."""
        rotation_enabled = cleaned_data.get("rotation_enabled", False)
        self.rating_scale_type = cleaned_data["rating_scale_type"]
        self.show_ratings_before_closed = cleaned_data.get("show_ratings_before_closed", False)
        if rotation_enabled and not self.rotation_enabled:
            self.enable_rotation(enabled_by=changed_by)
        elif not rotation_enabled and self.rotation_enabled:
            self.disable_rotation(disabled_by=changed_by)
        self.save()

    def enable_rotation(self, enabled_by: User) -> BookClubRotation:
        """Enable the rotation feature and create the initial rotation.

        Args:
            enabled_by: The admin user enabling the rotation.

        Returns:
            The created BookClubRotation instance.
        """
        if self.rotation_enabled:
            msg = "Rotation feature is already enabled for this book club."
            raise ValueError(msg)

        self.rotation_enabled = True
        self.save(update_fields=["rotation_enabled", "updated_at"])

        # Create the initial rotation with all current members
        return self.book_club.start_rotation(started_by=enabled_by)

    def disable_rotation(self, disabled_by: User) -> None:
        """Disable the rotation feature and end any active rotation.

        Args:
            disabled_by: The admin user disabling the rotation.
        """
        if not self.rotation_enabled:
            return

        # End the active rotation if one exists
        active_rotation = self.book_club.get_active_rotation()
        if active_rotation:
            active_rotation.end_rotation(ended_by=disabled_by)

        self.rotation_enabled = False
        self.save(update_fields=["rotation_enabled", "updated_at"])


class BookClubRotationQuerySet(models.QuerySet):
    """Custom QuerySet for BookClubRotation."""

    def for_book_club(self, book_club: BookClub) -> Self:
        """Filter rotations for a specific book club.

        Args:
            book_club: The book club to filter by.

        Returns:
            Filtered queryset of rotations for the book club.
        """
        return self.filter(book_club=book_club)

    def active_only(self) -> Self:
        """Filter to only active rotations.

        Returns:
            Filtered queryset of active rotations.
        """
        return self.filter(is_active=True)

    def with_member_counts(self) -> Self:
        """Annotate rotations with counts of in-rotation and out-of-rotation members.

        Returns:
            Queryset annotated with in_rotation_count and out_of_rotation_count.
        """
        return self.annotate(
            in_rotation_count=Count(
                "rotation_memberships",
                filter=models.Q(rotation_memberships__is_in_rotation=True),
            ),
            out_of_rotation_count=Count(
                "rotation_memberships",
                filter=models.Q(rotation_memberships__is_in_rotation=False),
            ),
        )


class BookClubRotationManager(models.Manager["BookClubRotation"]):
    """Custom manager for BookClubRotation."""

    def get_queryset(self) -> BookClubRotationQuerySet:
        """Return custom QuerySet."""
        return BookClubRotationQuerySet(self.model, using=self._db)

    def for_book_club(self, book_club: BookClub) -> BookClubRotationQuerySet:
        """Get rotations for a specific book club.

        Args:
            book_club: The book club to filter by.

        Returns:
            Filtered queryset of rotations.
        """
        return self.get_queryset().for_book_club(book_club)

    def active_only(self) -> BookClubRotationQuerySet:
        """Get only active rotations.

        Returns:
            Filtered queryset of active rotations.
        """
        return self.get_queryset().active_only()


class BookClubRotation(models.Model):
    """Represents a single rotation instance for a book club.

    A rotation tracks which members are currently "in rotation" vs "out of rotation".
    Only one rotation can be active per book club at a time.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="rotations",
    )
    rotation_number = models.PositiveIntegerField(
        help_text="Sequential number for this rotation (1st, 2nd, 3rd, etc.)",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Only one active rotation per book club",
    )
    started_at = models.DateTimeField(auto_now_add=True)
    started_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="rotations_started",
        help_text="Admin who started this rotation",
    )
    ended_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this rotation was ended/reset",
    )
    ended_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="rotations_ended",
        help_text="Admin who ended/reset this rotation",
    )

    objects = BookClubRotationManager()

    if TYPE_CHECKING:
        rotation_memberships: models.Manager[BookClubRotationMembership]
        history: models.Manager[BookClubRotationHistory]

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        ordering: ClassVar = ["-rotation_number"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["book_club", "is_active"],
                condition=models.Q(is_active=True),
                name="unique_active_rotation_per_book_club",
            ),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        status = "Active" if self.is_active else "Ended"
        return f"{self.book_club.name} - Rotation {self.rotation_number} ({status})"

    def remove_member(self, membership: BookClubMembership, removed_by: User) -> BookClubRotationMembership:
        """Remove a member from the rotation (mark as out of rotation).

        Args:
            membership: The membership to remove from the rotation.
            removed_by: The admin user removing the member.

        Returns:
            The updated BookClubRotationMembership instance.

        Raises:
            ValueError: If the member is not in the rotation.
            PermissionError: If removed_by is not an admin of the book club.
        """
        if not self.book_club.is_admin(removed_by):
            msg = f"{removed_by.username} is not an admin of this book club."
            raise PermissionError(msg)

        if not self.is_active:
            msg = "Cannot remove members from an inactive rotation."
            raise ValueError(msg)

        # Get the rotation membership
        try:
            rotation_membership = self.rotation_memberships.get(membership=membership)
        except BookClubRotationMembership.DoesNotExist:
            msg = f"{membership.user.username} is not in this rotation."
            raise ValueError(msg) from None

        if not rotation_membership.is_in_rotation:
            msg = f"{membership.user.username} is already out of rotation."
            raise ValueError(msg)

        # Update the rotation membership
        rotation_membership.is_in_rotation = False
        rotation_membership.removed_at = timezone.now()
        rotation_membership.removed_by = removed_by
        rotation_membership.save(update_fields=["is_in_rotation", "removed_at", "removed_by", "updated_at"])

        # Create history entry
        BookClubRotationHistory.objects.create(
            rotation=self,
            action_type=BookClubRotationHistory.ActionType.MEMBER_REMOVED,
            membership=membership,
            performed_by=removed_by,
        )

        # Log activity
        action.send(
            removed_by,
            verb="removed from rotation",
            target=membership.user,
            action_object=self.book_club,
        )

        return rotation_membership

    def toggle_member_rotation_status(
        self, membership: BookClubMembership, toggled_by: User
    ) -> BookClubRotationMembership:
        """Toggle a member's rotation status (in rotation <-> out of rotation).

        Args:
            membership: The membership to toggle.
            toggled_by: The admin user toggling the status.

        Returns:
            The updated BookClubRotationMembership instance.

        Raises:
            PermissionError: If toggled_by is not an admin of the book club.
            ValueError: If the rotation is not active.
        """
        if not self.book_club.is_admin(toggled_by):
            msg = f"{toggled_by.username} is not an admin of this book club."
            raise PermissionError(msg)

        if not self.is_active:
            msg = "Cannot toggle member status in an inactive rotation."
            raise ValueError(msg)

        # Get or create the rotation membership
        rotation_membership, created = self.rotation_memberships.get_or_create(
            membership=membership,
            defaults={
                "is_in_rotation": True,
                "removed_at": None,
                "removed_by": None,
            },
        )

        # If just created, they're now in rotation
        if created:
            # Create history entry
            BookClubRotationHistory.objects.create(
                rotation=self,
                action_type=BookClubRotationHistory.ActionType.MEMBER_ADDED,
                membership=membership,
                performed_by=toggled_by,
            )

            # Log activity
            action.send(
                toggled_by,
                verb="added to rotation",
                target=membership.user,
                action_object=self.book_club,
            )
        elif rotation_membership.is_in_rotation:
            # Remove from rotation
            return self.remove_member(membership, toggled_by)
        else:
            # Add back to rotation
            return self.add_member_to_rotation(membership, toggled_by)

        return rotation_membership

    def add_member_to_rotation(
        self, membership: BookClubMembership, added_by: User | None = None
    ) -> BookClubRotationMembership:
        """Add or restore a member to the rotation.

        Args:
            membership: The membership to add to the rotation.
            added_by: The admin user adding the member (optional, used for logging).

        Returns:
            The created or updated BookClubRotationMembership instance.
        """
        if not self.is_active:
            msg = "Cannot add members to an inactive rotation."
            raise ValueError(msg)

        # Get or create the rotation membership
        rotation_membership, created = self.rotation_memberships.get_or_create(
            membership=membership,
            defaults={
                "is_in_rotation": True,
                "removed_at": None,
                "removed_by": None,
            },
        )

        restored = False
        if not created and not rotation_membership.is_in_rotation:
            # Restore member to rotation
            rotation_membership.is_in_rotation = True
            rotation_membership.removed_at = None
            rotation_membership.removed_by = None
            rotation_membership.save(update_fields=["is_in_rotation", "removed_at", "removed_by", "updated_at"])
            restored = True

        # Log activity and create history if a member was added or restored
        if (created or restored) and added_by:
            # Create history entry
            BookClubRotationHistory.objects.create(
                rotation=self,
                action_type=BookClubRotationHistory.ActionType.MEMBER_ADDED,
                membership=membership,
                performed_by=added_by,
            )

            # Log activity
            action.send(
                added_by,
                verb="added to rotation",
                target=membership.user,
                action_object=self.book_club,
            )

        return rotation_membership

    def get_in_rotation_members(self) -> models.QuerySet[BookClubRotationMembership]:
        """Get members currently in the rotation.

        Returns:
            QuerySet of BookClubRotationMembership objects for members in rotation.
        """
        return self.rotation_memberships.filter(is_in_rotation=True).select_related("membership__user")

    def get_out_of_rotation_members(self) -> models.QuerySet[BookClubRotationMembership]:
        """Get members currently out of the rotation.

        Returns:
            QuerySet of BookClubRotationMembership objects for members out of rotation.
        """
        return self.rotation_memberships.filter(is_in_rotation=False).select_related("membership__user", "removed_by")

    def end_rotation(self, ended_by: User) -> None:
        """End this rotation (mark as inactive).

        Args:
            ended_by: The admin user ending the rotation.

        Raises:
            PermissionError: If ended_by is not an admin of the book club.
        """
        if not self.book_club.is_admin(ended_by):
            msg = f"{ended_by.username} is not an admin of this book club."
            raise PermissionError(msg)

        if not self.is_active:
            return

        self.is_active = False
        self.ended_at = timezone.now()
        self.ended_by = ended_by
        self.save(update_fields=["is_active", "ended_at", "ended_by"])

        # Create history entry
        BookClubRotationHistory.objects.create(
            rotation=self,
            action_type=BookClubRotationHistory.ActionType.ROTATION_ENDED,
            performed_by=ended_by,
        )

        # Log activity
        action.send(
            ended_by,
            verb="ended rotation",
            action_object=self.book_club,
        )


class BookClubRotationMembershipQuerySet(models.QuerySet):
    """Custom QuerySet for BookClubRotationMembership."""

    def for_rotation(self, rotation: BookClubRotation) -> Self:
        """Filter memberships for a specific rotation.

        Args:
            rotation: The rotation to filter by.

        Returns:
            Filtered queryset of rotation memberships.
        """
        return self.filter(rotation=rotation)

    def in_rotation_only(self) -> Self:
        """Filter to only members in rotation.

        Returns:
            Filtered queryset of members in rotation.
        """
        return self.filter(is_in_rotation=True)

    def out_of_rotation_only(self) -> Self:
        """Filter to only members out of rotation.

        Returns:
            Filtered queryset of members out of rotation.
        """
        return self.filter(is_in_rotation=False)

    def for_membership(self, membership: BookClubMembership) -> Self:
        """Filter by book club membership.

        Args:
            membership: The book club membership to filter by.

        Returns:
            Filtered queryset of rotation memberships for this membership.
        """
        return self.filter(membership=membership)


class BookClubRotationMembershipManager(models.Manager["BookClubRotationMembership"]):
    """Custom manager for BookClubRotationMembership."""

    def get_queryset(self) -> BookClubRotationMembershipQuerySet:
        """Return custom QuerySet."""
        return BookClubRotationMembershipQuerySet(self.model, using=self._db)

    def for_rotation(self, rotation: BookClubRotation) -> BookClubRotationMembershipQuerySet:
        """Get memberships for a specific rotation.

        Args:
            rotation: The rotation to filter by.

        Returns:
            Filtered queryset.
        """
        return self.get_queryset().for_rotation(rotation)

    def in_rotation_only(self) -> BookClubRotationMembershipQuerySet:
        """Get only members in rotation.

        Returns:
            Filtered queryset.
        """
        return self.get_queryset().in_rotation_only()

    def out_of_rotation_only(self) -> BookClubRotationMembershipQuerySet:
        """Get only members out of rotation.

        Returns:
            Filtered queryset.
        """
        return self.get_queryset().out_of_rotation_only()

    def for_membership(self, membership: BookClubMembership) -> BookClubRotationMembershipQuerySet:
        """Get rotation memberships for a book club membership.

        Args:
            membership: The book club membership to filter by.

        Returns:
            Filtered queryset.
        """
        return self.get_queryset().for_membership(membership)


class BookClubRotationMembership(TimestampedModel):
    """Junction table tracking each member's status within a specific rotation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    rotation = models.ForeignKey(
        BookClubRotation,
        on_delete=models.CASCADE,
        related_name="rotation_memberships",
    )
    membership = models.ForeignKey(
        BookClubMembership,
        on_delete=models.CASCADE,
        related_name="rotation_memberships",
    )
    is_in_rotation = models.BooleanField(
        default=True,
        help_text="True if member is in rotation, False if out of rotation",
    )
    removed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the member was removed from the rotation",
    )
    removed_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="rotation_members_removed",
        help_text="Admin who removed this member from the rotation",
    )

    objects = BookClubRotationMembershipManager()

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        unique_together: ClassVar = [["rotation", "membership"]]
        ordering: ClassVar = ["membership__user__username"]

    def __str__(self) -> str:
        """Return string representation."""
        status = "in rotation" if self.is_in_rotation else "out of rotation"
        return (
            f"{self.membership.user.username} - {self.rotation.book_club.name} "
            f"Rotation {self.rotation.rotation_number} ({status})"
        )


class BookClubRotationHistory(models.Model):
    """Event log for all rotation-related actions.

    Tracks rotation starts, member removals, member additions, and rotation resets.
    """

    class ActionType(models.TextChoices):
        """Action type choices for rotation history."""

        ROTATION_STARTED = "rotation_started", "Rotation Started"
        MEMBER_REMOVED = "member_removed", "Member Removed from Rotation"
        MEMBER_ADDED = "member_added", "Member Added to Rotation"
        ROTATION_ENDED = "rotation_ended", "Rotation Ended"
        ROTATION_RESET = "rotation_reset", "Rotation Reset"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    rotation = models.ForeignKey(
        BookClubRotation,
        on_delete=models.CASCADE,
        related_name="history",
    )
    action_type = models.CharField(
        max_length=20,
        choices=ActionType.choices,
        help_text="Type of action performed",
    )
    membership = models.ForeignKey(
        BookClubMembership,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="rotation_history",
        help_text="Relevant for member-specific actions (removed/added)",
    )
    performed_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="rotation_actions_performed",
        help_text="Admin who performed this action",
    )
    performed_at = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(
        blank=True,
        default="",
        help_text="Optional notes about this action (for future extensibility)",
    )

    class Meta:
        """Meta options."""

        ordering: ClassVar = ["-performed_at"]
        verbose_name_plural = "Book club rotation histories"

    def __str__(self) -> str:
        """Return string representation."""
        if self.membership:
            return (
                f"{self.get_action_type_display()}: {self.membership.user.username} "
                f"in {self.rotation.book_club.name} Rotation {self.rotation.rotation_number}"
            )
        return (
            f"{self.get_action_type_display()} - {self.rotation.book_club.name} "
            f"Rotation {self.rotation.rotation_number}"
        )


class BookManager(models.Manager["Book"]):
    """Custom manager for Book."""

    def find_in_club(
        self,
        book_club: BookClub,
        *,
        title: str,
        author: str,
        open_library_key: str = "",
    ) -> Book | None:
        """Find the book a club already has for this title and author.

        A club book is one that has been suggested in any of the club's polls or been its current
        book. It matches on the Open Library key when one is given, and otherwise on title and
        author, ignoring case and surrounding spaces. Where old data holds more than one match,
        the club's current book wins, then the most recently suggested one.

        Args:
            book_club: The club whose books to look in.
            title: The book's title.
            author: The book's author.
            open_library_key: The book's Open Library key, if known.

        Returns:
            The matching club book, or None when the club has no such book yet.
        """
        club_books = (
            book_club.get_all_books()
            .annotate(is_other=Case(When(id=book_club.current_book_id, then=Value(0)), default=Value(1)))
            .order_by("is_other", F("last_added").desc(nulls_last=True))
        )
        if open_library_key:
            book = club_books.filter(open_library_key=open_library_key).first()
            if book:
                return book
        return club_books.filter(title__iexact=title.strip(), author__iexact=author.strip()).first()

    def find_or_create_in_club(self, book_club: BookClub, data: Mapping[str, Any]) -> tuple[Book, bool]:
        """Return the club's existing book for this title and author, or create it.

        Every way of adding a book to a club's polls goes through here, so the same book
        suggested twice, or suggested after it was read, stays one Book. That keeps its suggestion
        history, ratings and notes together. When the club already has the book, any details it
        is missing (link, cover, Open Library data) are filled in from this one; details it
        already has are kept.

        Args:
            book_club: The club the book is being added to.
            data: The book's fields, as a book form cleans them: "title" and "author", plus
                optional "url", "open_library_key", "cover_id", "page_count" and
                "first_publish_year".

        Returns:
            The book, and True if it was created.
        """
        title = data["title"].strip()
        author = data["author"].strip()
        details: dict[str, Any] = {field: data.get(field) or None for field in BOOK_DETAIL_FIELDS}
        details["url"] = details["url"] or ""
        details["open_library_key"] = details["open_library_key"] or ""

        book = self.find_in_club(book_club, title=title, author=author, open_library_key=details["open_library_key"])
        if book is None:
            return self.create(title=title, author=author, **details), True

        missing = [field for field, value in details.items() if value and not getattr(book, field)]
        for field in missing:
            setattr(book, field, details[field])
        if missing:
            book.save(update_fields=missing)
        return book, False


# Optional Book fields that describe a book beyond its title and author
BOOK_DETAIL_FIELDS = ("url", "open_library_key", "cover_id", "page_count", "first_publish_year")


class Book(models.Model):
    """Book model."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=500)
    author = models.CharField(max_length=255)
    url = models.URLField(blank=True, max_length=500)

    # Open Library metadata (all optional for manual entry fallback)
    open_library_key = models.CharField(max_length=50, blank=True)
    cover_id = models.PositiveIntegerField(null=True, blank=True)
    page_count = models.PositiveIntegerField(null=True, blank=True)
    first_publish_year = models.PositiveIntegerField(null=True, blank=True)

    objects = BookManager()

    def __str__(self) -> str:
        """Return string representation."""
        if self.author:
            return f"{self.title} by {self.author}"
        return self.title

    @property
    def url_site_name(self) -> str:
        """Return the domain name from the book's URL.

        Returns:
            The domain name (e.g., "goodreads.com") or empty string if no URL.
        """
        if not self.url:
            return ""
        parsed = urllib.parse.urlparse(self.url)
        hostname = parsed.hostname or ""
        return hostname.removeprefix("www.")

    @property
    def cover_url_small(self) -> str:
        """Return small cover image URL from Open Library.

        Returns:
            The cover URL for small size, or empty string if no cover_id.
        """
        if not self.cover_id:
            return ""
        return f"https://covers.openlibrary.org/b/id/{self.cover_id}-S.jpg"

    @property
    def cover_url_medium(self) -> str:
        """Return medium cover image URL from Open Library.

        Returns:
            The cover URL for medium size, or empty string if no cover_id.
        """
        if not self.cover_id:
            return ""
        return f"https://covers.openlibrary.org/b/id/{self.cover_id}-M.jpg"


class BookRecommendationManager(RecommendationManagementMixin, models.Manager["BookRecommendation"]):
    """Manager for BookRecommendation model."""

    def made_by(self, user: User, club_ids: set[uuid.UUID] | None = None) -> models.QuerySet[BookRecommendation]:
        """Get a member's recommendations, newest first, optionally only in some clubs.

        Args:
            user: The member who made the recommendations.
            club_ids: Only include recommendations in these clubs. None includes every club.

        Returns:
            Queryset with the books, the club and the club book loaded.
        """
        recommendations = self.filter(recommended_by_user=user).select_related(
            "recommended_book", "source_book", "book_club"
        )
        if club_ids is not None:
            recommendations = recommendations.filter(book_club_id__in=club_ids)
        return recommendations

    def recommend(
        self,
        *,
        book_club: BookClub,
        source_book: Book,
        user: User,
        book_data: dict[str, Any],
        reason: str = "",
    ) -> BookRecommendation:
        """Create a recommendation along with the Book row for the recommended book.

        The recommended book gets its own Book row, which belongs to this recommendation and is
        deleted with it. It is never added to the club's library, polls or reading history.

        Args:
            book_club: The club whose read the recommendation hangs off.
            source_book: The club book the recommendation is based on ("if you liked this").
            user: The member making the recommendation.
            book_data: Book fields (title, author and optional url and Open Library metadata).
            reason: Optional short note on why.

        Returns:
            The new recommendation.
        """
        with transaction.atomic():
            recommended_book = Book.objects.create(
                title=book_data["title"],
                author=book_data["author"],
                url=book_data.get("url") or "",
                open_library_key=book_data.get("open_library_key") or "",
                cover_id=book_data.get("cover_id"),
                page_count=book_data.get("page_count"),
                first_publish_year=book_data.get("first_publish_year"),
            )
            recommendation = self.create(
                book_club=book_club,
                source_book=source_book,
                recommended_book=recommended_book,
                recommended_by_user=user,
                reason=reason.strip(),
            )
            # Club activity feed: "<member> recommended <book> to readers of <club book>"
            action.send(
                user,
                verb="recommended",
                target=recommendation,
                action_object=book_club,
            )
            return recommendation


class BookRecommendation(TimestampedModel):
    """A member's "if you liked this, try that" pick for a book the club read.

    The recommended book is usually one the club hasn't read. Each recommendation keeps
    who made it, so the club book's page can show who thinks the two are alike.
    """

    REASON_MAX_LENGTH = 200

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        "BookClub",
        on_delete=models.CASCADE,
        related_name="book_recommendations",
    )
    source_book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="recommendations_from",
        help_text="The club book this recommendation is based on",
    )
    recommended_book = models.OneToOneField(
        "Book",
        on_delete=models.CASCADE,
        related_name="recommendation",
        help_text="The book being recommended; owned by this recommendation",
    )
    recommended_by_user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="book_recommendations",
    )
    reason = models.CharField(max_length=REASON_MAX_LENGTH, blank=True)

    objects = BookRecommendationManager()

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        ordering: ClassVar = ["-created_at"]
        indexes: ClassVar = [models.Index(fields=["book_club", "source_book"])]

    def __str__(self) -> str:
        """Return the recommendation as the activity feed shows it after "<member> recommended".

        Returns:
            For example "Piranesi by Susanna Clarke to readers of The Remains of the Day".
        """
        return f"{self.recommended_book} to readers of {self.source_book.title}"

    def is_in_poll(self, poll: BookClubPoll) -> bool:
        """Check whether the recommended book is already one of a poll's options.

        Books match on title and author, ignoring case and surrounding spaces, since each poll
        option has its own Book row.

        Args:
            poll: The poll to look in. Its options should be prefetched.

        Returns:
            True if the poll already has this book as an option.
        """
        title = self.recommended_book.title.strip().casefold()
        author = self.recommended_book.author.strip().casefold()
        return any(
            option.book.title.strip().casefold() == title and option.book.author.strip().casefold() == author
            for option in poll.options.all()
        )

    def can_remove(self, user: User) -> bool:
        """Check if a user can remove this recommendation.

        The member who made it can remove it, and so can the club's admins.

        Args:
            user: The user who wants to remove it.

        Returns:
            True if the user can remove this recommendation.
        """
        return self.recommended_by_user_id == user.pk or self.book_club.is_admin(user)

    def remove(self) -> None:
        """Remove the recommendation, its activity feed entry, and the Book row it owns.

        Deleting the recommended book cascades to this recommendation.
        """
        with transaction.atomic():
            Action.objects.filter(
                target_content_type__app_label=self._meta.app_label,
                target_content_type__model=self._meta.model_name,
                target_object_id=str(self.pk),
            ).delete()
            self.recommended_book.delete()


class BookClubPollQuerySet(models.QuerySet):
    """Custom QuerySet for BookClubPoll."""

    def process_status_transitions(self) -> None:
        """Process poll status transitions based on current time.

        Updates poll statuses from DRAFT to ACTIVE/CANCELLED and ACTIVE to CLOSED.
        Auto-cancels polls that reached their start time with no options.
        Sends notifications for status changes (with deduplication).
        """
        now = timezone.now()

        # Check DRAFT polls that should transition
        draft_polls = self.filter(status=BookClubPoll.Status.DRAFT, poll_opens_at__lte=now)
        for poll in draft_polls:
            if not poll.options.exists():
                # Auto-cancel polls with no options
                poll.auto_cancel()
            else:
                # Transition to ACTIVE and notify members
                poll.status = BookClubPoll.Status.ACTIVE
                poll.save(update_fields=["status"])

                # Send POLL_OPEN_FOR_VOTING if not already sent
                if not SentReminderRecord.objects.has_been_sent(poll, "poll_opened", user=None):
                    context = {"poll": poll, "book_club": poll.book_club}
                    transaction.on_commit(
                        partial(notify_book_club, poll.book_club, NotificationType.POLL_OPEN_FOR_VOTING, context),
                        robust=True,
                    )
                    SentReminderRecord.objects.record_sent(poll, "poll_opened", user=None)

        # Check ACTIVE polls that have no options (edge case from migration or manual status changes)
        active_polls = self.filter(status=BookClubPoll.Status.ACTIVE)
        for poll in active_polls:
            if not poll.options.exists():
                # Auto-cancel ACTIVE polls with no options
                poll.auto_cancel()

        # Close ACTIVE polls that reached their end time and send notifications
        polls_to_close = self.filter(status=BookClubPoll.Status.ACTIVE, poll_closes_at__lte=now)
        for poll in polls_to_close:
            poll.status = BookClubPoll.Status.CLOSED
            poll.save(update_fields=["status"])

            # Send POLL_RESULTS_AVAILABLE if not already sent
            if not SentReminderRecord.objects.has_been_sent(poll, "poll_closed", user=None):
                context = {"poll": poll, "book_club": poll.book_club}
                transaction.on_commit(
                    partial(notify_book_club, poll.book_club, NotificationType.POLL_RESULTS_AVAILABLE, context),
                    robust=True,
                )
                SentReminderRecord.objects.record_sent(poll, "poll_closed", user=None)

    def active(self) -> Self:
        """Filter to active polls (currently open for voting).

        Returns:
            Filtered queryset of polls with ACTIVE status.
        """
        return self.filter(status=BookClubPoll.Status.ACTIVE)

    def accepting_suggestions(self) -> Self:
        """Filter to polls still taking book suggestions (voting hasn't opened yet).

        Returns:
            Filtered queryset of draft polls whose voting opens in the future, soonest first.
        """
        return self.filter(status=BookClubPoll.Status.DRAFT, poll_opens_at__gt=timezone.now()).order_by("poll_opens_at")

    def with_options(self) -> Self:
        """Eagerly load poll options with related books and suggesters.

        Returns:
            Queryset with poll options, books, and added_by_user prefetched.
        """
        return self.prefetch_related(
            models.Prefetch(
                "options",
                queryset=BookClubPollOption.objects.select_related("book", "added_by_user").order_by("option_index"),
            ),
        )

    def with_vote_statistics(self) -> Self:
        """Eagerly load all vote data for displaying comprehensive results.

        Returns:
            Queryset with votes, voters, vote options, and poll options prefetched.
        """
        return self.prefetch_related(
            models.Prefetch(
                "votes",
                queryset=BookClubPollVote.objects.select_related("user").prefetch_related("vote_options__option__book"),
            ),
            "options__book",
            "options__added_by_user",
        )

    def closed(self) -> Self:
        """Filter to closed polls (including canceled polls).

        Returns:
            Filtered queryset of polls that have closed or been canceled.
        """
        return self.filter(status__in=[BookClubPoll.Status.CLOSED, BookClubPoll.Status.CANCELLED])

    def recently_closed(self, hours: int = 24) -> Self:
        """Filter to recently closed polls within specified hours.

        Args:
            hours: Number of hours to look back (default 24).

        Returns:
            Filtered queryset of polls closed within the time window.
        """
        cutoff_time = timezone.now() - timedelta(hours=hours)
        return self.filter(
            status__in=[BookClubPoll.Status.CLOSED, BookClubPoll.Status.CANCELLED],
            poll_closes_at__gte=cutoff_time,
        )


class BookClubPollManager(PollManagementMixin, models.Manager["BookClubPoll"]):
    """Custom manager for BookClubPoll."""

    def get_queryset(self) -> BookClubPollQuerySet:
        """Return custom QuerySet."""
        return BookClubPollQuerySet(self.model, using=self._db)

    def active(self) -> BookClubPollQuerySet:
        """Get queryset of active polls.

        Returns:
            Queryset filtered to active polls.
        """
        return self.get_queryset().active()

    def accepting_suggestions(self) -> BookClubPollQuerySet:
        """Get queryset of polls still taking book suggestions.

        Returns:
            Queryset of draft polls whose voting opens in the future.
        """
        return self.get_queryset().accepting_suggestions()

    def with_options(self) -> BookClubPollQuerySet:
        """Get queryset with poll options eagerly loaded.

        Returns:
            Queryset with poll options and books prefetched.
        """
        return self.get_queryset().with_options()

    def with_vote_statistics(self) -> BookClubPollQuerySet:
        """Get queryset with vote data eagerly loaded for displaying results.

        Returns:
            Queryset with votes, voters, vote options, and poll options prefetched.
        """
        return self.get_queryset().with_vote_statistics()

    def create_with_books(  # noqa: PLR0913
        self,
        book_club: BookClub,
        owned_by_user: User,
        voting_type: str,
        poll_closes_at: models.DateTimeField,
        books_data: list[dict[str, Any]],
        *,
        poll_opens_at: datetime | None = None,
    ) -> BookClubPoll:
        """Create a poll with associated books and poll options.

        All database operations are atomic - either all succeed or all fail.

        Args:
            book_club: The book club this poll belongs to.
            owned_by_user: The admin user creating the poll.
            voting_type: Either 'standard' or 'ranked_choice'.
            poll_closes_at: When the poll closes.
            books_data: List of dicts with 'title', 'author', and optional 'suggested_by' (User) keys.
            poll_opens_at: When voting opens (defaults to now if not provided).

        Returns:
            The created BookClubPoll instance.
        """
        with transaction.atomic():
            # Create the poll
            create_kwargs: dict[str, Any] = {
                "book_club": book_club,
                "owned_by_user": owned_by_user,
                "voting_type": voting_type,
                "poll_closes_at": poll_closes_at,
            }
            if poll_opens_at is not None:
                create_kwargs["poll_opens_at"] = poll_opens_at
            poll = self.create(**create_kwargs)

            # Add each book as an option, reusing the club's own Book when it already has one
            index = 0
            for book_data in books_data:
                book, _ = Book.objects.find_or_create_in_club(book_club, book_data)
                if poll.options.filter(book=book).exists():
                    continue
                index += 1
                BookClubPollOption.objects.create(
                    poll=poll,
                    book=book,
                    option_index=index,
                    added_by_user=book_data.get("suggested_by"),
                )

        return poll

    def get_active_poll_for_book_club(self, book_club: BookClub) -> BookClubPoll | None:
        """Get the soonest closing active poll for a book club.

        Args:
            book_club: The book club to get the active poll for.

        Returns:
            The active poll with the soonest close time, or None if no active polls exist.
        """
        return (
            self.get_queryset().filter(book_club=book_club).active().with_options().order_by("poll_closes_at").first()
        )

    def get_visible_poll_for_book_club(self, book_club: BookClub, user: User) -> BookClubPoll | None:
        """Get the soonest closing poll visible to a user for a book club.

        A poll is visible to a user if:
        - The poll is ACTIVE (visible to all members), OR
        - The poll is DRAFT and the user is an admin or manager, OR
        - The poll is DRAFT and the user is a designated poll suggester

        Args:
            book_club: The book club to get the visible poll for.
            user: The user to check visibility for.

        Returns:
            The visible poll with the soonest close time, or None if no visible polls exist.
        """
        # Get all DRAFT and ACTIVE polls for this book club, ordered by close time
        polls = (
            self.get_queryset()
            .filter(
                book_club=book_club,
                status__in=[BookClubPoll.Status.DRAFT, BookClubPoll.Status.ACTIVE],
            )
            .with_options()
            .order_by("poll_closes_at")
        )

        # Filter polls based on visibility rules
        for poll in polls:
            # ACTIVE polls are visible to all members
            if poll.status == BookClubPoll.Status.ACTIVE:
                return poll

            # DRAFT polls are visible if user is admin/manager or a designated suggester
            if poll.status == BookClubPoll.Status.DRAFT and (
                book_club.is_admin_or_manager(user) or poll.is_poll_suggester(user)
            ):
                return poll

        return None

    def get_visible_polls_for_book_club(self, book_club: BookClub, user: User) -> list[BookClubPoll]:
        """Get all polls visible to a user for a book club.

        A poll is visible to a user if:
        - The poll is ACTIVE (visible to all members), OR
        - The poll is DRAFT and the user is an admin or manager, OR
        - The poll is DRAFT and the user is a designated poll suggester

        Args:
            book_club: The book club to get visible polls for.
            user: The user to check visibility for.

        Returns:
            List of all visible polls, ordered by close time.
        """
        # Get all DRAFT and ACTIVE polls for this book club, ordered by close time
        polls = (
            self.get_queryset()
            .filter(
                book_club=book_club,
                status__in=[BookClubPoll.Status.DRAFT, BookClubPoll.Status.ACTIVE],
            )
            .with_options()
            .order_by("poll_closes_at")
        )

        # Filter polls based on visibility rules
        # ACTIVE polls are visible to all members
        # DRAFT polls are visible if user is admin/manager or a designated suggester
        return [
            poll
            for poll in polls
            if poll.status == BookClubPoll.Status.ACTIVE
            or (
                poll.status == BookClubPoll.Status.DRAFT
                and (book_club.is_admin_or_manager(user) or poll.is_poll_suggester(user))
            )
        ]

    def closed(self) -> BookClubPollQuerySet:
        """Get queryset of closed polls.

        Returns:
            Queryset filtered to closed polls.
        """
        return self.get_queryset().closed()

    def recently_closed(self, hours: int = 24) -> BookClubPollQuerySet:
        """Get queryset of recently closed polls.

        Args:
            hours: Number of hours to look back.

        Returns:
            Queryset filtered to recently closed polls.
        """
        return self.get_queryset().recently_closed(hours=hours)

    def get_poll_history_for_book_club(
        self,
        book_club: BookClub,
    ) -> BookClubPollQuerySet:
        """Get all closed polls for a book club ordered by close date (most recent first).

        Args:
            book_club: The book club to get poll history for.

        Returns:
            Queryset of closed polls ordered by poll_closes_at descending.
            Excludes canceled polls.
        """
        return (
            self.get_queryset()
            .filter(book_club=book_club, status=BookClubPoll.Status.CLOSED)
            .with_options()
            .order_by("-poll_closes_at")
        )

    def create_poll(  # noqa: PLR0913
        self,
        book_club: BookClub,
        owned_by_user: User,
        voting_type: str,
        poll_opens_at: timezone.datetime,
        poll_closes_at: timezone.datetime,
        *,
        title: str = "",
    ) -> BookClubPoll:
        """Create a new poll and log the activity.

        Args:
            book_club: The book club for this poll.
            owned_by_user: The user creating the poll.
            voting_type: The voting type (RANKED_CHOICE or STANDARD).
            poll_opens_at: When voting opens.
            poll_closes_at: When the poll closes.
            title: Optional custom title for the poll.

        Returns:
            The created poll instance.
        """
        poll = self.create(
            book_club=book_club,
            owned_by_user=owned_by_user,
            voting_type=voting_type,
            poll_opens_at=poll_opens_at,
            poll_closes_at=poll_closes_at,
            title=title,
        )

        # Log activity
        action.send(
            owned_by_user,
            verb="created book poll",
            target=poll,
            action_object=book_club,
        )

        return poll

    def duplicate_poll(
        self,
        source_poll: BookClubPoll,
        owned_by_user: User,
        poll_opens_at: timezone.datetime,
        poll_closes_at: timezone.datetime,
        title: str = "",
    ) -> BookClubPoll:
        """Duplicate an existing poll with all its configuration, books, and suggestors.

        Creates a new poll with the same voting type, books, and selected suggestors
        as the source poll, but with new times and owner.

        Args:
            source_poll: The poll to duplicate.
            owned_by_user: The user creating the new poll.
            poll_opens_at: When voting opens for the new poll.
            poll_closes_at: When the new poll closes.
            title: Optional custom title for the new poll.

        Returns:
            The created poll instance with all books and configuration copied.
        """
        with transaction.atomic():
            # Create the new poll with same config as source
            new_poll = self.create_poll(
                book_club=source_poll.book_club,
                owned_by_user=owned_by_user,
                voting_type=source_poll.voting_type,
                poll_opens_at=poll_opens_at,
                poll_closes_at=poll_closes_at,
                title=title,
            )

            # Copy the poll options
            for option in source_poll.options.select_related("book", "added_by_user").all():
                # The copy suggests the same books, so its options point at the same Book rows
                BookClubPollOption.objects.create(
                    poll=new_poll,
                    book=option.book,
                    option_index=option.option_index,
                    added_by_user=option.added_by_user,
                )

            # Copy selected_suggestors if they exist
            if source_poll.selected_suggestors.exists():
                new_poll.selected_suggestors.set(source_poll.selected_suggestors.all())

        return new_poll


class BookClubPoll(TimestampedModel):
    """Poll for selecting books in a book club."""

    class VotingType(models.TextChoices):
        """Voting type choices."""

        RANKED_CHOICE = "ranked_choice", "Ranked Choice"
        STANDARD = "standard", "Standard"

    class Status(models.TextChoices):
        """Poll status choices."""

        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Canceled"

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
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        help_text="Current poll status",
    )
    poll_opens_at = models.DateTimeField(
        default=timezone.now,
        help_text="When voting opens (suggestions can be added before this time)",
    )
    poll_closes_at = models.DateTimeField(help_text="When voting closes and poll results are finalized")
    selected_suggestors = models.ManyToManyField(
        User,
        related_name="polls_can_suggest_in",
        blank=True,
        help_text="Members selected to suggest books for this poll (for PICK_X poll suggestor type)",
    )
    title = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Title for the poll. Pre-filled with a default but can be customized or left blank.",
    )

    objects = BookClubPollManager()

    def __str__(self) -> str:
        """Return string representation."""
        return self.title or f"Book Poll for {self.book_club.name}"

    @property
    def display_title(self) -> str:
        """Return the poll title.

        Returns:
            The poll title (may be an empty string).
        """
        return self.title

    @classmethod
    def create_poll(  # noqa: PLR0913
        cls,
        book_club: BookClub,
        owned_by_user: User,
        voting_type: str,
        poll_opens_at: timezone.datetime,
        poll_closes_at: timezone.datetime,
        *,
        title: str = "",
    ) -> Self:
        """Create a new poll and log the activity.

        Args:
            book_club: The book club for this poll.
            owned_by_user: The user creating the poll.
            voting_type: The voting type (RANKED_CHOICE or STANDARD).
            poll_opens_at: When voting opens.
            poll_closes_at: When the poll closes.
            title: Optional custom title for the poll.

        Returns:
            The created poll instance.
        """
        poll = cls.objects.create(
            book_club=book_club,
            owned_by_user=owned_by_user,
            voting_type=voting_type,
            poll_opens_at=poll_opens_at,
            poll_closes_at=poll_closes_at,
            title=title,
        )

        # Log activity
        action.send(
            owned_by_user,
            verb="created book poll",
            target=poll,
            action_object=book_club,
        )

        return poll

    def has_user_voted(self, user: User) -> bool:
        """Check if a user has voted in this poll.

        Args:
            user: The user to check.

        Returns:
            True if the user has voted, False otherwise.
        """
        return self.votes.filter(user=user).exists()

    def get_promised_votes(self) -> list[PromisedVote]:
        """Get the votes in this poll that rest on a promise to finish the current book.

        Shown to the club so members can check that people who voted on a promise go on to rate the book.

        Returns:
            One entry per such vote, oldest first, saying whether the member has since rated the book.
        """
        votes = list(
            self.votes.filter(promise__isnull=False).select_related("user", "promise__book").order_by("created_at")
        )
        # When each promise was kept: ratings from before rated_at existed fall back to created_at
        ratings = {
            (rating.rated_by_user_id, rating.book_id): rating
            for rating in BookClubRating.objects.filter(
                book_club=self.book_club,
                rated_by_user__in=[vote.user for vote in votes],
                book__in=[vote.promise.book for vote in votes if vote.promise],
                rating__isnull=False,
            )
        }
        promised = []
        for vote in votes:
            if not vote.promise:
                continue
            rating = ratings.get((vote.user.id, vote.promise.book.id))
            promised.append(
                PromisedVote(
                    user=vote.user,
                    book=vote.promise.book,
                    kept=rating is not None,
                    rated_at=(rating.rated_at or rating.created_at) if rating else None,
                    late=bool(rating and rating.is_historical),
                )
            )
        return promised

    def get_user_vote(self, user: User) -> BookClubPollVote | None:
        """Get the user's vote for this poll.

        Args:
            user: The user whose vote to retrieve.

        Returns:
            The user's vote if it exists, None otherwise.
        """
        return self.votes.filter(user=user).first()

    def has_started(self) -> bool:
        """Check if the poll voting period has started.

        Returns:
            True if voting has started (poll_opens_at has passed OR poll was opened early), False otherwise.
        """
        return timezone.now() >= self.poll_opens_at or self.status == self.Status.ACTIVE

    def is_accepting_suggestions(self) -> bool:
        """Check if the poll is in the suggestion phase (before voting opens).

        Returns:
            True if suggestions can be added (before poll_opens_at AND poll not opened early), False otherwise.
        """
        return timezone.now() < self.poll_opens_at and self.status != self.Status.ACTIVE

    def is_active(self) -> bool:
        """Check if the poll is currently active (open for voting).

        Returns:
            True if the poll is open for voting (between poll_opens_at and poll_closes_at), False otherwise.
        """
        return self.status == self.Status.ACTIVE

    def is_closed(self) -> bool:
        """Check if the poll has closed.

        Returns:
            True if the poll has closed, False otherwise.
        """
        return self.status in (self.Status.CLOSED, self.Status.CANCELLED)

    def is_canceled(self) -> bool:
        """Check if the poll has been canceled.

        Returns:
            True if the poll has been canceled, False otherwise.
        """
        return self.status == self.Status.CANCELLED

    def should_auto_cancel(self) -> bool:
        """Check if the poll should be auto-canceled.

        A poll should be auto-canceled if:
        - The voting period has started (poll_opens_at has passed)
        - There are no options to vote on
        - The poll is still in DRAFT status

        Returns:
            True if the poll should be auto-canceled, False otherwise.
        """
        now = timezone.now()
        return self.status == self.Status.DRAFT and now >= self.poll_opens_at and not self.options.exists()

    def auto_cancel(self) -> None:
        """Cancel the poll and log the activity.

        This is typically called when a poll reaches its start time with no options.
        """
        self.status = self.Status.CANCELLED
        self.save(update_fields=["status"])

        # Log activity
        action.send(
            self.owned_by_user,
            verb="canceled book poll (no options)",
            target=self,
            action_object=self.book_club,
        )

    def check_and_auto_cancel(self) -> bool:
        """Check if poll should be auto-canceled and cancel it if needed.

        Returns:
            True if the poll was auto-canceled, False otherwise.
        """
        if self.should_auto_cancel():
            self.auto_cancel()
            return True
        return False

    def cancel_poll(self, canceled_by_user: User) -> None:
        """Cancel the poll manually (admin action).

        This method allows admins to manually cancel a poll before it closes.
        Can only cancel DRAFT or ACTIVE polls. CLOSED or already CANCELLED polls
        cannot be canceled.

        Args:
            canceled_by_user: The user who is canceling the poll.

        Raises:
            ValueError: If the poll is already CLOSED or CANCELLED.
        """
        if self.status in (self.Status.CLOSED, self.Status.CANCELLED):
            msg = f"Cannot cancel poll with status {self.status}"
            raise ValueError(msg)

        self.status = self.Status.CANCELLED
        self.save(update_fields=["status"])

        # Log activity
        action.send(
            canceled_by_user,
            verb="canceled book poll",
            target=self,
            action_object=self.book_club,
        )

    def close_poll_early(self, closed_by_user: User) -> None:
        """Close an active poll early (admin action).

        This method allows admins to manually close an active poll before the scheduled
        close time. The poll will be set to CLOSED status and can be finalized like any
        normally completed poll. Can only close ACTIVE polls that have at least one vote.

        The closing time moves to now, so anything that asks when the poll closed (Wrapped, the poll
        list, "closed on" lines) gets the real date rather than the one it was planned to close on.

        Args:
            closed_by_user: The user who is closing the poll early.

        Raises:
            ValueError: If the poll is not ACTIVE or has no votes.
        """
        if self.status != self.Status.ACTIVE:
            msg = f"Cannot close poll early with status {self.status}. Poll must be ACTIVE."
            raise ValueError(msg)

        if not self.votes.exists():
            msg = "Cannot close poll early. Poll must have at least one vote."
            raise ValueError(msg)

        self.status = self.Status.CLOSED
        self.poll_closes_at = min(self.poll_closes_at, timezone.now())
        self.save(update_fields=["status", "poll_closes_at"])

        # Notify all book club members that results are available
        context = {"poll": self, "book_club": self.book_club}
        transaction.on_commit(
            partial(notify_book_club, self.book_club, NotificationType.POLL_RESULTS_AVAILABLE, context),
            robust=True,
        )

        # Log activity
        action.send(
            closed_by_user,
            verb="ended book poll early",
            target=self,
            action_object=self.book_club,
        )

    def open_poll_early(self, opened_by_user: User) -> None:
        """Open a draft poll early (admin action).

        This method allows admins to manually open a draft poll before the scheduled
        open time. The poll will be set to ACTIVE status and open for voting immediately.
        Can only open DRAFT polls that have at least one option.

        Args:
            opened_by_user: The user who is opening the poll early.

        Raises:
            ValueError: If the poll is not DRAFT or has no options.
        """
        if self.status != self.Status.DRAFT:
            msg = f"Cannot open poll early with status {self.status}. Poll must be DRAFT."
            raise ValueError(msg)

        if not self.options.exists():
            msg = "Cannot open poll early. Poll must have at least one book option."
            raise ValueError(msg)

        self.status = self.Status.ACTIVE
        self.save(update_fields=["status"])

        # Notify all book club members that voting has started
        context = {"poll": self, "book_club": self.book_club}
        if not SentReminderRecord.objects.has_been_sent(self, "poll_opened", user=None):
            transaction.on_commit(
                partial(notify_book_club, self.book_club, NotificationType.POLL_OPEN_FOR_VOTING, context),
                robust=True,
            )
            SentReminderRecord.objects.record_sent(self, "poll_opened", user=None)

        # Log activity
        action.send(
            opened_by_user,
            verb="opened book poll early",
            target=self,
            action_object=self.book_club,
        )

    def calculate_winner(self) -> BookClubPollOption | None:
        """Calculate the winning option based on voting type.

        For standard voting, returns the option with the most votes.
        For ranked-choice voting, delegates to `calculate_ranked_choice_rounds()` so
        this always agrees with the round-by-round breakdown shown on the poll detail
        page, including how it breaks ties (Borda points, not earliest-added option).

        Returns:
            The winning option, or None if there are no votes or no options.
        """
        if not self.options.exists():
            return None

        if self.voting_type == self.VotingType.STANDARD:
            return self._calculate_standard_winner()

        rcv_result = self.calculate_ranked_choice_rounds()
        if not rcv_result or not rcv_result.winner_option_id:
            return None
        return next((option for option in self.options.all() if option.id == rcv_result.winner_option_id), None)

    def _calculate_standard_winner(self) -> BookClubPollOption | None:
        """Calculate winner for standard voting (most votes wins).

        Returns:
            The option with the most votes, or None if no votes.
        """
        # Count first-rank votes for each option
        return (
            self.options.annotate(vote_count=Count("vote_options", filter=models.Q(vote_options__rank=1)))
            .order_by("-vote_count")
            .first()
        )

    def calculate_ranked_choice_rounds(self) -> RCVResult | None:
        """Calculate RCV winner with detailed round-by-round data for visualization.

        Returns:
            RCVResult with complete round data, or None if no votes.
        """
        # Get all votes with their ranked options
        votes = list(self.votes.prefetch_related("vote_options__option").all())
        if not votes:
            return None

        # Get all options as candidates
        remaining_options = set(self.options.all())
        total_ballots = len(votes)
        majority_threshold = total_ballots / 2

        rounds: list[RCVRoundResult] = []

        round_number = 0
        while len(remaining_options) > 1:
            round_number += 1
            round_result = self._calculate_rcv_round(votes, remaining_options, round_number, majority_threshold)
            rounds.append(round_result)

            if round_result.winner_option_id:
                return RCVResult(
                    winner_option_id=round_result.winner_option_id,
                    rounds=rounds,
                    total_ballots=total_ballots,
                    exhausted_ballots=total_ballots - round_result.total_active_votes,
                )

            if round_result.eliminated_option_id:
                # Find and remove the eliminated option
                eliminated = next(opt for opt in remaining_options if opt.id == round_result.eliminated_option_id)
                remaining_options.remove(eliminated)

        # Only one option remains - it wins
        if remaining_options:
            final_winner = next(iter(remaining_options))
            round_number += 1
            active_votes = sum(1 for vote in votes if vote.vote_options.filter(option=final_winner).exists())
            rounds.append(
                RCVRoundResult(
                    round_number=round_number,
                    vote_counts={final_winner.id: active_votes},
                    total_active_votes=active_votes,
                    majority_threshold=majority_threshold,
                    eliminated_option_id=None,
                    winner_option_id=final_winner.id,
                    transfers=[],
                    is_tie_break=False,
                )
            )
            return RCVResult(
                winner_option_id=final_winner.id,
                rounds=rounds,
                total_ballots=total_ballots,
                exhausted_ballots=total_ballots - active_votes,
            )

        return None

    def _calculate_rcv_round(
        self,
        votes: list[BookClubPollVote],
        remaining_options: set[BookClubPollOption],
        round_number: int,
        majority_threshold: float,
    ) -> RCVRoundResult:
        """Calculate a single round of instant-runoff voting.

        Args:
            votes: All votes in the poll.
            remaining_options: Options still in contention.
            round_number: Current round number.
            majority_threshold: Votes needed for majority (total/2).

        Returns:
            RCVRoundResult with round outcome.
        """
        # Count first-choice votes for each remaining option
        vote_counts: dict[BookClubPollOption, int] = dict.fromkeys(remaining_options, 0)
        votes_for_option: dict[BookClubPollOption, list[BookClubPollVote]] = {opt: [] for opt in remaining_options}

        active_votes = 0
        for vote in votes:
            top_choice = self._get_top_choice(vote, remaining_options)
            if top_choice:
                vote_counts[top_choice] += 1
                votes_for_option[top_choice].append(vote)
                active_votes += 1

        # Check if any option has a majority
        for option, count in vote_counts.items():
            if count > majority_threshold:
                return RCVRoundResult(
                    round_number=round_number,
                    vote_counts={opt.id: cnt for opt, cnt in vote_counts.items()},
                    total_active_votes=active_votes,
                    majority_threshold=majority_threshold,
                    eliminated_option_id=None,
                    winner_option_id=option.id,
                    transfers=[],
                    is_tie_break=False,
                )

        # No majority - find option to eliminate
        min_votes = min(vote_counts.values())
        options_to_eliminate = [opt for opt, cnt in vote_counts.items() if cnt == min_votes]

        # Check if all remaining options are tied
        if len(options_to_eliminate) == len(remaining_options):
            # Use Borda points to break the final tie
            points, rank_breakdown = self._calculate_borda_points(votes, remaining_options)
            max_points = max(points.values())
            options_with_max_points = [opt for opt, pts in points.items() if pts == max_points]

            # If points break the tie, use highest points winner
            # Otherwise fall back to option_index
            tiebreaker_used = len(options_with_max_points) == 1
            tie_winner = (
                options_with_max_points[0]
                if tiebreaker_used
                else min(options_with_max_points, key=lambda x: x.option_index)
            )

            borda_points = RCVBordaPoints(
                option_points={opt.id: pts for opt, pts in points.items()},
                option_rank_breakdown={opt.id: ranks for opt, ranks in rank_breakdown.items()},
                total_books=self.options.count(),
                tiebreaker_used=tiebreaker_used,
            )

            return RCVRoundResult(
                round_number=round_number,
                vote_counts={opt.id: cnt for opt, cnt in vote_counts.items()},
                total_active_votes=active_votes,
                majority_threshold=majority_threshold,
                eliminated_option_id=None,
                winner_option_id=tie_winner.id,
                transfers=[],
                is_tie_break=True,
                borda_points=borda_points,
            )

        # Eliminate option with fewest votes
        is_tie_break = len(options_to_eliminate) > 1
        borda_points = None

        if is_tie_break:
            # Use Borda points to break elimination tie (lowest points eliminated)
            points, rank_breakdown = self._calculate_borda_points(votes, set(options_to_eliminate))
            min_points = min(points.values())
            options_with_min_points = [opt for opt, pts in points.items() if pts == min_points]

            # If points break the tie, eliminate lowest points option
            # Otherwise fall back to option_index
            tiebreaker_used = len(options_with_min_points) == 1
            option_to_eliminate = (
                options_with_min_points[0]
                if tiebreaker_used
                else min(options_with_min_points, key=lambda x: x.option_index)
            )

            borda_points = RCVBordaPoints(
                option_points={opt.id: pts for opt, pts in points.items()},
                option_rank_breakdown={opt.id: ranks for opt, ranks in rank_breakdown.items()},
                total_books=self.options.count(),
                tiebreaker_used=tiebreaker_used,
            )
        else:
            option_to_eliminate = options_to_eliminate[0]

        # Calculate vote transfers
        transfers = self._calculate_vote_transfers(
            votes_for_option[option_to_eliminate],
            option_to_eliminate,
            remaining_options - {option_to_eliminate},
        )

        return RCVRoundResult(
            round_number=round_number,
            vote_counts={opt.id: cnt for opt, cnt in vote_counts.items()},
            total_active_votes=active_votes,
            majority_threshold=majority_threshold,
            eliminated_option_id=option_to_eliminate.id,
            winner_option_id=None,
            transfers=transfers,
            is_tie_break=is_tie_break,
            borda_points=borda_points,
        )

    def _get_top_choice(
        self, vote: BookClubPollVote, remaining_options: set[BookClubPollOption]
    ) -> BookClubPollOption | None:
        """Get the highest-ranked option still in contention for a vote."""
        ranked = vote.vote_options.filter(option__in=remaining_options).order_by("rank")
        if ranked.exists():
            first = ranked.first()
            if first and first.option:
                return first.option
        return None

    def _calculate_vote_transfers(
        self,
        votes_to_transfer: list[BookClubPollVote],
        from_option: BookClubPollOption,
        remaining_options: set[BookClubPollOption],
    ) -> list[RCVVoteTransfer]:
        """Calculate how votes transfer after an option is eliminated."""
        transfer_counts: dict[UUID | None, list[UUID]] = {}

        for vote in votes_to_transfer:
            next_choice = self._get_top_choice(vote, remaining_options)
            to_id = next_choice.id if next_choice else None
            if to_id not in transfer_counts:
                transfer_counts[to_id] = []
            transfer_counts[to_id].append(vote.user.id)

        return [
            RCVVoteTransfer(
                from_option_id=from_option.id,
                to_option_id=to_option_id,
                vote_count=len(voter_ids),
                voter_ids=voter_ids,
            )
            for to_option_id, voter_ids in transfer_counts.items()
        ]

    def _calculate_borda_points(
        self,
        votes: list[BookClubPollVote],
        options_to_score: set[BookClubPollOption],
    ) -> tuple[dict[BookClubPollOption, int], dict[BookClubPollOption, dict[int, int]]]:
        """Calculate Borda-style points for tied options.

        Points are calculated as: N points for 1st choice, N-1 for 2nd, etc.
        where N is the total number of options in the poll (not just remaining ones).

        Args:
            votes: All votes in the poll.
            options_to_score: Options to calculate points for.

        Returns:
            Tuple of (option -> total_points, option -> {rank: count}).
        """
        total_books = self.options.count()

        points: dict[BookClubPollOption, int] = dict.fromkeys(options_to_score, 0)
        rank_breakdown: dict[BookClubPollOption, dict[int, int]] = {opt: {} for opt in options_to_score}

        for vote in votes:
            ranked_options = vote.vote_options.filter(option__in=options_to_score).select_related("option")
            for vote_option in ranked_options:
                rank = vote_option.rank
                option = vote_option.option
                points_for_rank = total_books - rank + 1  # 1st = N, 2nd = N-1, etc.
                points[option] += points_for_rank
                rank_breakdown[option][rank] = rank_breakdown[option].get(rank, 0) + 1

        return points, rank_breakdown

    def select_random_suggesters(self, selected_by: User, exclude_ids: Iterable[str] = ()) -> list[User]:
        """Randomly select members to suggest books for this poll (PICK_X type).

        Selects X random members from eligible members (in-cycle if cycles enabled, else all members)
        and stores them in the selected_suggestors M2M field. If there are fewer than X eligible
        members, all eligible members are selected.

        Args:
            selected_by: The admin or manager user performing the selection.
            exclude_ids: IDs of eligible members the admin took out of this draw.

        Returns:
            List of selected users.

        Raises:
            ValueError: If poll suggester type is not PICK_X.
            PermissionError: If the user is not an admin or manager.
        """
        # Verify admin or manager permissions
        if not self.book_club.is_admin_or_manager(selected_by):
            msg = "Only admins or managers can select poll suggesters"
            raise PermissionError(msg)

        # Get configuration
        config = self.book_club.get_configuration()
        if not config or config.poll_suggestor_type != BookClubConfiguration.PollSuggesterType.PICK_X:
            msg = "Poll suggester type must be PICK_X to select random suggesters"
            raise ValueError(msg)

        if not config.poll_suggestor_x:
            msg = "poll_suggestor_x must be set for PICK_X type"
            raise ValueError(msg)

        # Get eligible members
        if self.book_club.is_rotation_enabled():
            # Get members in the active rotation
            active_rotation = self.book_club.get_active_rotation()
            if active_rotation:
                eligible_members = [rm.membership.user for rm in active_rotation.get_in_rotation_members()]
            else:
                # No active rotation - fall back to all members
                eligible_members = list(self.book_club.members.all())
        else:
            # Rotations not enabled - use all members
            eligible_members = list(self.book_club.members.all())

        # Filter out bad standing members if restriction is enabled
        if config.restrict_suggesting_bad_standing:
            # Get bad standing member user IDs
            bad_standing_user_ids = set(
                self.book_club.memberships.filter(status=BookClubMembership.Status.BAD).values_list(
                    "user_id", flat=True
                )
            )
            # Filter out bad standing members
            eligible_members = [user for user in eligible_members if user.id not in bad_standing_user_ids]

        # Filter based on reading requirements if configured
        if config.suggestor_permission_type != BookClubConfiguration.SuggesterPermissionType.FREE:
            eligible_members = [user for user in eligible_members if self.book_club.can_user_suggest(user)[0]]

        # Leave out members the admin took out of this draw
        excluded = {str(member_id) for member_id in exclude_ids}
        eligible_members = [user for user in eligible_members if str(user.id) not in excluded]

        # Select members: if we have enough, randomly select X; otherwise, select all
        num_to_select = min(len(eligible_members), config.poll_suggestor_x)
        selected = random.sample(eligible_members, num_to_select) if num_to_select > 0 else []

        # Store selections
        self.selected_suggestors.set(selected)

        # Send push notifications to selected suggestors
        for user in selected:
            transaction.on_commit(
                partial(
                    notify_user,
                    user,
                    NotificationType.POLL_SUGGESTOR_SELECTED,
                    {"poll": self, "book_club": self.book_club},
                ),
                robust=True,
            )

        return selected

    def get_selected_suggesters_display(self) -> str:
        """Get formatted string of selected suggesters for display.

        Returns:
            Comma-separated list of usernames, or empty string if no selections.
        """
        suggesters = self.selected_suggestors.all().order_by("username")
        return ", ".join(user.username for user in suggesters)

    def get_suggestions_per_member(self) -> int:
        """Calculate how many suggestions each selected member can make.

        When there are fewer selected members (M) than the ideal number of options (X),
        this calculates N such that M * N >= X, ensuring enough poll options.

        Returns:
            Number of suggestions each member can add (minimum 1).

        Example:
            - If X=3 and M=3: returns 1 (normal case, 3*1=3)
            - If X=3 and M=2: returns 2 (shortage case, 2*2=4 >= 3)
            - If X=5 and M=2: returns 3 (shortage case, 2*3=6 >= 5)
        """
        config = self.book_club.get_configuration()
        if not config or config.poll_suggestor_type != BookClubConfiguration.PollSuggesterType.PICK_X:
            return 1

        selected_count = self.selected_suggestors.count()
        if selected_count == 0:
            return 1

        ideal_options = config.poll_suggestor_x or 1

        # If we have enough members, each adds 1
        if selected_count >= ideal_options:
            return 1

        # Otherwise, calculate ceil(X / M) to ensure M * N >= X
        return math.ceil(ideal_options / selected_count)

    def is_poll_suggester(self, user: User) -> bool:
        """Check if a user is a designated suggester for this poll.

        This checks if the user is eligible to participate in the suggestion phase,
        regardless of whether they've used their suggestion quota. Used for determining
        poll visibility and access to edit existing suggestions.

        Args:
            user: The user to check.

        Returns:
            True if the user is a designated suggester, False otherwise.
        """
        # Get book club configuration
        config = self.book_club.get_configuration()

        # Check if user is in bad standing and suggesting is restricted
        if config and config.restrict_suggesting_bad_standing:
            membership = self.book_club.memberships.filter(user=user).first()
            if not membership or membership.status == BookClubMembership.Status.BAD:
                return False

        # Admin-controlled: only admins and managers can suggest
        if not config or config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED:
            return self.book_club.is_admin_or_manager(user)

        # Check based on poll suggester type
        suggester_type = config.poll_suggestor_type

        # PICK_X - check if user is in selected suggesters
        if suggester_type == BookClubConfiguration.PollSuggesterType.PICK_X:
            return self.selected_suggestors.filter(id=user.id).exists()

        # ONE_PER_MEMBER - any member can suggest
        return suggester_type == BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER and (
            self.book_club.is_member(user)
        )

    def can_user_add_option(self, user: User) -> bool:  # noqa: PLR0911
        """Check if a user can add an option to this poll.

        Options can only be added during the suggestion phase (before voting opens).
        Once the poll starts, no one (including admins) can add or modify options.

        Args:
            user: The user to check permissions for.

        Returns:
            True if the user can add an option, False otherwise.
        """
        # Options can only be added during suggestion phase (before poll opens)
        if not self.is_accepting_suggestions():
            return False

        # Get book club configuration
        config = self.book_club.get_configuration()

        # Check if user is in bad standing and suggesting is restricted
        if config and config.restrict_suggesting_bad_standing:
            membership = self.book_club.memberships.filter(user=user).first()
            if not membership or membership.status == BookClubMembership.Status.BAD:
                return False

        # Admins and managers can always add options during suggestion phase (to add on behalf of members)
        if self.book_club.is_admin_or_manager(user):
            return True

        # Check reading requirements for all suggester types
        can_suggest, _ = self.book_club.can_user_suggest(user)
        if not can_suggest:
            return False

        # Admin-controlled: only admins and managers can add
        if not config or config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED:
            return self.book_club.is_admin_or_manager(user)

        # Check based on poll suggester type
        suggester_type = config.poll_suggestor_type

        # PICK_X - check if user is in selected suggesters and hasn't reached limit
        if suggester_type == BookClubConfiguration.PollSuggesterType.PICK_X:
            if not self.selected_suggestors.filter(id=user.id).exists():
                return False
            options_added = self.options.filter(added_by_user=user).count()
            allowed_suggestions = self.get_suggestions_per_member()
            return options_added < allowed_suggestions

        # ONE_PER_MEMBER - check rotation, membership, and whether user already added an option
        if suggester_type == BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER:
            return (
                self.book_club.is_member(user)
                and not self.options.filter(added_by_user=user).exists()
                and self.book_club.is_user_eligible_for_rotation(user)
            )

        # Return False for all other/unknown types
        return False

    def set_winner_as_current_book(self, set_by_user: User) -> tuple[BookClubPollOption | None, bool]:
        """Calculate the poll winner and set it as the book club's current book.

        Args:
            set_by_user: The admin user setting the current book.

        Returns:
            Tuple of (winning_option, was_set) where was_set is True if successfully set.

        Raises:
            PermissionError: If the user is not an admin of the book club.
            ValueError: If the poll has no winner (no votes or options).
        """
        winner_option = self.calculate_winner()
        if not winner_option:
            msg = "Cannot set current book: poll has no winner"
            raise ValueError(msg)

        self.book_club.set_current_book(
            book=winner_option.book,
            set_by_user=set_by_user,
            poll=self,
        )

        return (winner_option, True)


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
    added_by_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="poll_options_added",
        help_text="User who added this poll option",
    )
    note = models.CharField(
        max_length=SUGGESTION_NOTE_MAX_LENGTH,
        blank=True,
        default="",
        help_text="Short note from the suggester on why they picked this book (shown only when the club allows notes)",
    )

    class Meta:
        """Meta options."""

        ordering: ClassVar = ["option_index"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"Option {self.option_index}: {self.book.title}"

    def get_total_votes(self) -> int:
        """Get the total number of votes for this option.

        Counts votes where this option appears at any rank.

        Returns:
            The total number of votes for this option.
        """
        return self.vote_options.values("vote").distinct().count()

    def has_votes(self) -> bool:
        """Check if this option has received any votes.

        Returns:
            True if the option has at least one vote, False otherwise.
        """
        return self.vote_options.exists()

    def get_vote_breakdown(self) -> dict[int, list[User]]:
        """Get voters grouped by rank for this option.

        Returns:
            Dict mapping rank (1=first choice) to list of users.
            Example: {1: [user1, user2], 2: [user3], 3: [user4]}
        """
        breakdown: dict[int, list[User]] = {}
        for vote_option in self.vote_options.select_related("vote__user"):
            rank = vote_option.rank
            if rank not in breakdown:
                breakdown[rank] = []
            breakdown[rank].append(vote_option.vote.user)
        return breakdown


class BookClubPollVoteManager(models.Manager["BookClubPollVote"]):
    """Custom manager for BookClubPollVote model."""

    def create_vote(
        self,
        poll: BookClubPoll,
        user: User,
        option_ranks: dict[uuid.UUID, int],
    ) -> BookClubPollVote:
        """Create or update a vote with ranked options.

        Args:
            poll: The poll to vote in.
            user: The user casting the vote.
            option_ranks: Dictionary mapping option UUIDs to their rank (1=first choice).

        Returns:
            The created or updated vote.

        Raises:
            ValueError: If the poll is closed or option IDs are invalid.
        """
        if not poll.is_active():
            msg = "Cannot vote on a closed poll"
            raise ValueError(msg)

        # Verify all option IDs belong to this poll
        valid_option_ids = set(poll.options.values_list("id", flat=True))
        if not set(option_ranks.keys()).issubset(valid_option_ids):
            msg = "Invalid option IDs provided"
            raise ValueError(msg)

        with transaction.atomic():
            # Delete existing vote if it exists
            self.filter(poll=poll, user=user).delete()

            # Create new vote, marked when it rests on a promise to finish the current book
            vote = self.create(poll=poll, user=user, promise=poll.book_club.get_promise_backing_vote(user))

            # Create vote options with ranks
            vote_options = [
                BookClubPollVoteOption(
                    vote=vote,
                    option_id=option_id,
                    rank=rank,
                )
                for option_id, rank in option_ranks.items()
            ]
            BookClubPollVoteOption.objects.bulk_create(vote_options)

        return vote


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
    promise = models.ForeignKey(
        "CurrentBookPromise",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="votes",
        help_text="Set when the member could only vote because they promised to finish the current book",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = BookClubPollVoteManager()

    class Meta:
        """Meta options."""

        unique_together: ClassVar = [["poll", "user"]]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username}'s vote on poll {self.poll.id}"

    def get_ranked_options(self) -> list[BookClubPollOption]:
        """Get the options in ranked order.

        Returns:
            List of options ordered by rank (first choice first).
        """
        return [vo.option for vo in self.vote_options.select_related("option").order_by("rank")]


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


class MeetingQuerySet(models.QuerySet):
    """Custom QuerySet for Meeting."""

    def upcoming(self) -> Self:
        """Filter to upcoming meetings (meeting_at is in the future).

        Returns:
            Filtered queryset of meetings that haven't happened yet, ordered by meeting_at.
        """
        return self.filter(meeting_at__gte=timezone.now()).order_by("meeting_at")


# Members are asked to rate a meeting's place at this local time the day after the meeting.
RATE_PLACE_REMINDER_TIME = time(10, 0)


class MeetingManager(MeetingManagementMixin, models.Manager["Meeting"]):
    """Custom manager for Meeting."""

    def next_by_club(self, club_ids: Iterable[UUID], user: User) -> dict[UUID, Meeting]:
        """Find each club's next upcoming meeting, with the user's own RSVP attached.

        Args:
            club_ids: The clubs to look in.
            user: The member whose answer to attach as ``my_rsvp`` (None if they haven't answered).

        Returns:
            Club id to its soonest upcoming meeting. Clubs with no upcoming meeting are left out.
        """
        meetings = (
            self.get_queryset()
            .filter(book_club_id__in=list(club_ids))
            .upcoming()
            .prefetch_related(models.Prefetch("rsvps", queryset=MeetingRSVP.objects.filter(user=user)))
        )
        next_meetings: dict[UUID, Meeting] = {}
        for meeting in meetings:
            if meeting.book_club_id not in next_meetings:
                meeting.my_rsvp = meeting.rsvp_for(user)  # type: ignore[attr-defined]
                next_meetings[meeting.book_club_id] = meeting
        return next_meetings

    def get_queryset(self) -> MeetingQuerySet:
        """Return custom QuerySet."""
        return MeetingQuerySet(self.model, using=self._db)

    def upcoming(self) -> MeetingQuerySet:
        """Get queryset of upcoming meetings.

        Returns:
            Queryset filtered to upcoming meetings.
        """
        return self.get_queryset().upcoming()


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
    meeting_location = models.CharField(max_length=500, blank=True, default="")
    timezone = models.CharField(
        max_length=50,
        default="UTC",
        help_text="IANA timezone of the scheduler (e.g., 'America/Los_Angeles')",
    )
    proposal = models.OneToOneField(
        "MeetingProposal",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="meeting",
    )

    objects = MeetingManager()

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.book_club.name} - {self.book.title} on {self.meeting_at}"

    def log_scheduled(self, scheduled_by: User) -> None:
        """Add "<member> scheduled a meeting for <book>" to the club feed.

        Args:
            scheduled_by: The member who scheduled the meeting.
        """
        action.send(
            scheduled_by,
            verb="scheduled a meeting for",
            target=self.book,
            action_object=self.book_club,
        )

    def generate_ics(self) -> str:
        """Generate ICS calendar file content for this meeting.

        Returns:
            str: ICS file content as a string.
        """
        event = CalendarEvent(
            title=f"{self.book_club.name}: {self.book.title}",
            start_time=self.meeting_at,
            end_time=self.meeting_at + timedelta(hours=1),
            location=self.meeting_location or None,
        )
        generator = CalendarGenerator()
        return generator.generate_ics(event)

    def generate_calendar_links(self) -> dict[str, str]:
        """Generate calendar links for multiple providers.

        Returns:
            dict: Dictionary with provider names as keys and calendar URLs as values.
                Includes: google, outlook, office365, yahoo, and apple (ICS).
        """
        event = CalendarEvent(
            title=f"{self.book_club.name}: {self.book.title}",
            start_time=self.meeting_at,
            end_time=self.meeting_at + timedelta(hours=1),
            location=self.meeting_location or None,
        )
        generator = CalendarGenerator()

        return {
            "google": generator.generate_link(event, "google"),
            "outlook": generator.generate_link(event, "outlook"),
            "office365": generator.generate_link(event, "office365"),
            "yahoo": generator.generate_link(event, "yahoo"),
        }

    def rsvps_by_response(self) -> dict[str, list[MeetingRSVP]]:
        """Group this meeting's RSVPs by response, ordered by username.

        Uses prefetched ``rsvps`` (with users) when available.

        Returns:
            Dict with keys "going", "maybe" and "not_going", each a list of RSVPs.
        """
        grouped: dict[str, list[MeetingRSVP]] = {choice: [] for choice in MeetingRSVP.Response.values}
        for rsvp in sorted(self.rsvps.all(), key=lambda r: r.user.username.lower()):
            grouped[rsvp.response].append(rsvp)
        return grouped

    def rsvp_for(self, user: User) -> MeetingRSVP | None:
        """Return the given user's RSVP for this meeting, if any.

        Uses prefetched ``rsvps`` when available.

        Returns:
            The user's RSVP, or None if they haven't answered.
        """
        return next((rsvp for rsvp in self.rsvps.all() if rsvp.user_id == user.pk), None)

    @property
    def is_past(self) -> bool:
        """Whether the meeting time has already passed."""
        return self.meeting_at < timezone.now()

    @property
    def rate_place_reminder_at(self) -> datetime:
        """When to ask members to rate this meeting's place: 10 AM the next day, in the meeting's timezone.

        Unknown or empty timezones fall back to UTC.
        """
        try:
            zone = ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError, ValueError:
            zone = ZoneInfo("UTC")
        next_day = self.meeting_at.astimezone(zone).date() + timedelta(days=1)
        return datetime.combine(next_day, RATE_PLACE_REMINDER_TIME, tzinfo=zone)

    @property
    def can_rate_place(self) -> bool:
        """Whether members can rate this meeting's location: it has one and the meeting has happened."""
        return bool(self.meeting_location.strip()) and self.is_past


# A place's club average shows once this many different members have rated it, so one
# member's own rating can't be read off the average.
MIN_RATERS_FOR_CLUB_AVERAGE = 2


class ClubPlace(NamedTuple):
    """A meeting location summed up across every rating club members gave it.

    Only the club average and how many members rated it are shared. Each member's own
    rating stays private, and ``your_rating`` is only ever the viewing member's own.
    """

    name: str
    club_average: float | None
    rater_count: int
    your_rating: float | None


class MeetingPlaceSummary(NamedTuple):
    """Place ratings to show alongside one past meeting.

    ``your_rating`` is the viewing member's own stars for this meeting. The club figures
    cover every meeting held at the same place and follow the same privacy rule as
    ``club_places``: they are ``None`` until enough different members have rated it.
    """

    your_rating: int | None
    club_average: float | None
    club_rater_count: int | None


def _place_key(location: str) -> str:
    """Group locations typed with different spacing or capitals as one place."""
    return " ".join(location.split()).casefold()


class MeetingPlaceRatingManager(models.Manager["MeetingPlaceRating"]):
    """Custom manager for MeetingPlaceRating."""

    def ratings_by_meeting(self, user: User, meetings: Iterable[Meeting]) -> dict[UUID, int]:
        """Map each meeting's id to the user's rating of its location, for meetings they rated.

        Args:
            user: The member whose ratings to read.
            meetings: Meetings to look up.

        Returns:
            Dict of meeting id to rating (1-5).
        """
        return dict(
            self.filter(user=user, meeting__in=list(meetings)).values_list("meeting_id", "rating"),
        )

    def club_places(self, book_club: BookClub, user: User) -> list[ClubPlace]:
        """Summarize the places a club's members have rated, best first.

        Ratings for meetings at the same location are grouped: locations match ignoring
        capitals and extra spaces, and the place shows under its most recent spelling.
        A place's club average is shown only once ``MIN_RATERS_FOR_CLUB_AVERAGE``
        different members have rated it. Places below that show only if the viewing
        member rated them, with their own rating and no club average.

        Args:
            book_club: The club whose meetings to include.
            user: The viewing member, whose own rating is added to each place.

        Returns:
            Places with a club average first (highest first), then the rest, each by name.
        """
        ratings = self.filter(meeting__book_club=book_club).select_related("meeting").order_by("-meeting__meeting_at")
        grouped: dict[str, list[MeetingPlaceRating]] = defaultdict(list)
        for rating in ratings:
            location = rating.meeting.meeting_location.strip()
            if location:
                grouped[_place_key(location)].append(rating)

        places = []
        for group in grouped.values():
            rater_count = len({rating.user_id for rating in group})
            own = [rating.rating for rating in group if rating.user_id == user.pk]
            if rater_count < MIN_RATERS_FOR_CLUB_AVERAGE and not own:
                continue
            club_average = (
                round(sum(rating.rating for rating in group) / len(group), 1)
                if rater_count >= MIN_RATERS_FOR_CLUB_AVERAGE
                else None
            )
            places.append(
                ClubPlace(
                    name=" ".join(group[0].meeting.meeting_location.split()),
                    club_average=club_average,
                    rater_count=rater_count,
                    your_rating=round(sum(own) / len(own), 1) if own else None,
                )
            )
        return sorted(
            places,
            key=lambda place: (place.club_average is None, -(place.club_average or 0), place.name.casefold()),
        )

    def summaries_for_meetings(
        self, book_club: BookClub, user: User, meetings: Iterable[Meeting]
    ) -> dict[UUID, MeetingPlaceSummary]:
        """Map each rateable meeting's id to its place summary for one member.

        Meetings that can't be rated (upcoming, or no location) are left out.

        Args:
            book_club: The club the meetings belong to.
            user: The viewing member.
            meetings: Meetings to summarize.

        Returns:
            Dict of meeting id to that meeting's place summary.
        """
        rateable = [meeting for meeting in meetings if meeting.can_rate_place]
        if not rateable:
            return {}
        places = {_place_key(place.name): place for place in self.club_places(book_club, user)}
        own = self.ratings_by_meeting(user, rateable)
        summaries = {}
        for meeting in rateable:
            place = places.get(_place_key(meeting.meeting_location))
            has_average = place is not None and place.club_average is not None
            summaries[meeting.pk] = MeetingPlaceSummary(
                your_rating=own.get(meeting.pk),
                club_average=place.club_average if has_average and place else None,
                club_rater_count=place.rater_count if has_average and place else None,
            )
        return summaries


class MeetingPlaceRating(TimestampedModel):
    """A member's 1-5 star rating of where a past meeting was held."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    meeting = models.ForeignKey(
        Meeting,
        on_delete=models.CASCADE,
        related_name="place_ratings",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="meeting_place_ratings",
    )
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)],
        help_text="How much the member liked the meeting's location, 1-5 stars",
    )

    objects = MeetingPlaceRatingManager()

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(fields=["meeting", "user"], name="unique_meeting_place_rating_per_user"),
            models.CheckConstraint(
                condition=Q(rating__gte=1) & Q(rating__lte=5),
                name="meeting_place_rating_between_1_and_5",
            ),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user} rated {self.meeting.meeting_location} {self.rating}/5"


class BookNoteQuerySet(models.QuerySet):
    """Custom QuerySet for BookNote.

    Notes are private. Every read should go through ``for_user`` so that a query can only
    ever return the requesting member's own notes.
    """

    def for_user(self, user: User) -> Self:
        """Filter to notes written by one user.

        Args:
            user: The member whose notes to return.

        Returns:
            Queryset of that user's notes only.
        """
        return self.filter(user=user)


class BookNoteManager(models.Manager["BookNote"]):
    """Custom manager for BookNote."""

    def get_queryset(self) -> BookNoteQuerySet:
        """Return custom QuerySet."""
        return BookNoteQuerySet(self.model, using=self._db)

    def for_user(self, user: User) -> BookNoteQuerySet:
        """Get queryset of one user's notes.

        Args:
            user: The member whose notes to return.

        Returns:
            Queryset of that user's notes only.
        """
        return self.get_queryset().for_user(user)

    def note_for(self, book_club: BookClub, book: Book, user: User) -> BookNote | None:
        """Return a member's own note on a club book, if they have one.

        Args:
            book_club: The club the book is read in.
            book: The book the note is about.
            user: The member who wrote it.

        Returns:
            The member's note, or None.
        """
        return self.for_user(user).filter(book_club=book_club, book=book).first()

    def book_ids_with_notes(self, book_club: BookClub, user: User) -> set[uuid.UUID]:
        """Return the ids of the club books a member has written notes on.

        Only the ids come back, never the text, so lists can mark which books have notes.

        Args:
            book_club: The club the books are read in.
            user: The member whose notes to look for.

        Returns:
            Set of book ids.
        """
        return set(self.for_user(user).filter(book_club=book_club).values_list("book_id", flat=True))

    def save_for(self, book_club: BookClub, book: Book, user: User, body: str) -> BookNote | None:
        """Create, update, or clear a member's own note on a club book.

        Blank text deletes the note so an emptied notes box leaves nothing behind.

        Args:
            book_club: The club the book is read in.
            book: The book the note is about.
            user: The member writing it.
            body: The note text.

        Returns:
            The saved note, or None when the text was blank and the note was cleared.
        """
        if not body.strip():
            self.for_user(user).filter(book_club=book_club, book=book).delete()
            return None
        note, _ = self.update_or_create(book_club=book_club, book=book, user=user, defaults={"body": body})
        return note


class BookNote(TimestampedModel):
    """A member's private notes on a club book, such as things they want to bring up at the meeting.

    Notes live on the book rather than a meeting because members often finish the book before a
    meeting is scheduled. Meetings reach the note through their book.

    Only the member who wrote a note can ever see it. It is deliberately not registered in
    the Django admin, not exposed through MCP tools, and not shown to club admins.
    """

    MAX_LENGTH = 5000

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="private_book_notes",
    )
    book = models.ForeignKey(
        Book,
        on_delete=models.CASCADE,
        related_name="private_notes",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="book_notes",
    )
    body = models.TextField(max_length=MAX_LENGTH)

    objects = BookNoteManager()

    class Meta(TimestampedModel.Meta):
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(fields=["book_club", "book", "user"], name="unique_book_note_per_member"),
        ]

    def __str__(self) -> str:
        """Return a string that never includes the note text."""
        return f"Private note {self.pk}"


class MeetingProposalQuerySet(models.QuerySet):
    """Custom QuerySet for MeetingProposal."""

    def process_status_transitions(self) -> None:
        """Process proposal status transitions based on current time.

        Updates proposal statuses from OPEN to CLOSED when closes_at has passed.
        """
        now = timezone.now()

        # Close OPEN proposals that reached their closes_at time
        self.filter(status=MeetingProposal.Status.OPEN, closes_at__lte=now).update(status=MeetingProposal.Status.CLOSED)


class MeetingProposalManager(models.Manager["MeetingProposal"]):
    """Custom manager for MeetingProposal."""

    def get_queryset(self) -> MeetingProposalQuerySet:
        """Return custom queryset."""
        return MeetingProposalQuerySet(self.model, using=self._db)

    def process_status_transitions(self) -> None:
        """Process proposal status transitions based on current time."""
        self.get_queryset().process_status_transitions()

    def create_with_slots(  # noqa: PLR0913
        self,
        book_club: BookClub,
        created_by: User,
        title: str,
        selected_dates: list[str],
        *,
        time_start: models.TimeField,
        time_end: models.TimeField,
        closes_at: models.DateTimeField,
        description: str = "",
        timezone_name: str = "",
    ) -> MeetingProposal:
        """Create a meeting proposal.

        Time slots are generated dynamically based on member availability queries,
        not pre-created in the database.

        Args:
            book_club: The book club this proposal belongs to.
            created_by: The user creating the proposal.
            title: Title of the meeting.
            selected_dates: List of date strings in YYYY-MM-DD format.
            time_start: Start time for each day.
            time_end: End time for each day.
            closes_at: When availability responses close.
            description: Optional description.
            timezone_name: Fixed IANA timezone, or blank for legacy viewer-local slots.

        Returns:
            The created MeetingProposal instance.
        """
        return self.create(
            book_club=book_club,
            created_by=created_by,
            title=title,
            description=description,
            selected_dates=selected_dates,
            time_start=time_start,
            time_end=time_end,
            closes_at=closes_at,
            timezone=timezone_name,
            status=MeetingProposal.Status.OPEN,
        )


class MeetingProposal(TimestampedModel):
    """Proposal for scheduling a book club meeting with when2meet-style availability tracking."""

    class Status(models.TextChoices):
        """Status choices for meeting proposals."""

        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"
        SCHEDULED = "scheduled", "Scheduled"
        CANCELLED = "cancelled", "Canceled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="meeting_proposals",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="created_meeting_proposals",
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    selected_dates = models.JSONField(
        default=list,
        help_text="List of selected dates in YYYY-MM-DD format",
    )
    time_start = models.TimeField()
    time_end = models.TimeField()
    timezone = models.CharField(max_length=63, blank=True, default="")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    closes_at = models.DateTimeField(
        help_text="When availability responses close",
    )

    objects = MeetingProposalManager()

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        ordering: ClassVar = ["-created_at"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.title} for {self.book_club.name}"

    def format_selected_dates(
        self,
        *,
        include_year: bool = False,
        max_display: int | None = None,
    ) -> str:
        """Format selected_dates as a comma-separated display string.

        Args:
            include_year: Whether to include year in date formatting. If False,
                year is only included when dates span multiple years.
            max_display: Maximum number of dates to show before truncating.
                If None, shows all dates.

        Returns:
            Formatted date string (e.g., "Dec 20, Dec 22, Dec 24" or
            "Dec 20, Dec 22 (+2 more)")
        """
        if not self.selected_dates:
            return ""

        # Parse dates
        parsed_dates = [datetime.fromisoformat(d).date() for d in self.selected_dates]
        parsed_dates.sort()

        # Determine if we need years (spans multiple years or explicitly requested)
        years = {d.year for d in parsed_dates}
        show_year = include_year or len(years) > 1

        # Format dates
        formatted_dates = []
        base_year = parsed_dates[0].year if parsed_dates else None

        for date in parsed_dates:
            # Include year if: explicitly requested, spans multiple years, or different from base
            if show_year and date.year != base_year:
                formatted_dates.append(date.strftime("%b %-d, %Y"))
            else:
                formatted_dates.append(date.strftime("%b %-d"))

        # Truncate if max_display specified
        if max_display is not None and len(formatted_dates) > max_display:
            displayed = formatted_dates[:max_display]
            remaining = len(formatted_dates) - max_display
            return ", ".join(displayed) + f" (+{remaining} more)"

        return ", ".join(formatted_dates)

    @property
    def dates_display(self) -> str:
        """Get formatted display string for dates (no year unless spanning years).

        Returns:
            Formatted date string suitable for summary views.
        """
        return self.format_selected_dates(include_year=False, max_display=None)

    @property
    def dates_display_short(self) -> str:
        """Get truncated formatted display string (max 3 dates shown).

        Returns:
            Formatted date string truncated to 3 dates with count.
        """
        return self.format_selected_dates(include_year=False, max_display=3)

    def get_time_slots(self) -> list[models.DateTimeField]:
        """Generate list of 15-minute time slots for selected dates.

        Returns:
            List of datetime objects representing each 15-minute slot.
        """
        slots = []
        slot_timezone = ZoneInfo(self.timezone) if self.timezone else timezone.get_current_timezone()
        for date_str in self.selected_dates:
            current_date = datetime.fromisoformat(date_str).date()

            # Combine date with start time
            current_datetime = timezone.make_aware(
                datetime.combine(current_date, self.time_start),
                timezone=slot_timezone,
            )
            end_datetime = timezone.make_aware(
                datetime.combine(current_date, self.time_end),
                timezone=slot_timezone,
            )

            # Generate 15-minute slots for this day
            while current_datetime < end_datetime:
                slots.append(current_datetime)
                current_datetime += timedelta(minutes=15)

        # Sort slots chronologically
        slots.sort()
        return slots

    def get_availability_summary(self) -> dict[models.DateTimeField, dict[str, int]]:
        """Get aggregated availability counts for each time slot.

        Returns:
            Dictionary mapping datetime to counts of unavailable/available responses.
        """
        slots = self.get_time_slots()

        # Fetch all availabilities for this proposal in ONE query instead of N queries
        all_availabilities = self.availabilities.values("datetime", "availability_level")

        # Group by datetime and availability_level in Python
        counts_by_slot: dict[models.DateTimeField, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        for avail in all_availabilities:
            counts_by_slot[avail["datetime"]][avail["availability_level"]] += 1

        # Build the summary dictionary with proper level names
        unavailable_level = MeetingAvailability.AvailabilityLevel.UNAVAILABLE
        available_level = MeetingAvailability.AvailabilityLevel.AVAILABLE

        summary = {}
        for slot in slots:
            slot_counts = counts_by_slot[slot]
            summary[slot] = {
                "unavailable": slot_counts[unavailable_level],
                "available": slot_counts[available_level],
            }

        return summary

    def get_best_time_slots(
        self,
        limit: int = 5,
        summary: dict[models.DateTimeField, dict[str, int]] | None = None,
    ) -> list[tuple[models.DateTimeField, int]]:
        """Get the time slots with the most availability.

        Scoring: available=1 point, unavailable=0 points.

        Args:
            limit: Maximum number of slots to return.
            summary: Optional pre-computed availability summary to avoid re-querying.

        Returns:
            List of (datetime, score) tuples sorted by score descending.
        """
        if summary is None:
            summary = self.get_availability_summary()

        scored_slots = [(slot, counts["available"]) for slot, counts in summary.items()]

        # Sort by score descending, then by datetime ascending
        scored_slots.sort(key=lambda x: (-x[1], x[0]))

        return scored_slots[:limit]

    def get_user_availability(self, user: User) -> dict[models.DateTimeField, int]:
        """Get a specific user's availability for all time slots.

        Args:
            user: The user to get availability for.

        Returns:
            Dictionary mapping datetime to availability level (0/1).
        """
        availabilities = self.availabilities.filter(user=user)
        return {avail.datetime: avail.availability_level for avail in availabilities}

    async def aget_user_availability(self, user: User) -> dict[datetime, int]:
        """Async version of get_user_availability.

        Args:
            user: The user to get availability for.

        Returns:
            Dictionary mapping datetime to availability level (0/1).
        """
        availabilities = [a async for a in self.availabilities.filter(user=user)]
        return {avail.datetime: avail.availability_level for avail in availabilities}

    async def aget_availability_summary(self) -> dict[datetime, dict[str, int]]:
        """Async version of get_availability_summary.

        Returns:
            Dictionary mapping datetime to counts of unavailable/available responses.
        """
        slots = self.get_time_slots()

        # Fetch all availabilities for this proposal in ONE query
        all_availabilities = [a async for a in self.availabilities.values("datetime", "availability_level")]

        # Group by datetime and availability_level in Python
        counts_by_slot: dict[models.DateTimeField, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        for avail in all_availabilities:
            counts_by_slot[avail["datetime"]][avail["availability_level"]] += 1

        # Build the summary dictionary with proper level names
        unavailable_level = MeetingAvailability.AvailabilityLevel.UNAVAILABLE
        available_level = MeetingAvailability.AvailabilityLevel.AVAILABLE

        summary = {}
        for slot in slots:
            slot_counts = counts_by_slot[slot]
            summary[slot] = {
                "unavailable": slot_counts[unavailable_level],
                "available": slot_counts[available_level],
            }

        return summary

    def is_accepting_availability(self) -> bool:
        """Check if the proposal is still accepting availability responses.

        A proposal accepts availability when:
        - It has OPEN status, AND
        - The closes_at datetime has not yet passed

        Returns:
            True if availability can be updated, False otherwise.
        """
        if self.status != self.Status.OPEN:
            return False
        return timezone.now() < self.closes_at


class MeetingAvailability(models.Model):
    """User availability for specific time slots in a meeting proposal."""

    class AvailabilityLevel(models.IntegerChoices):
        """Availability level choices."""

        UNAVAILABLE = 0, "Unavailable"
        AVAILABLE = 1, "Available"

    proposal = models.ForeignKey(
        MeetingProposal,
        on_delete=models.CASCADE,
        related_name="availabilities",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="meeting_availabilities",
    )
    datetime = models.DateTimeField()
    availability_level = models.IntegerField(
        choices=AvailabilityLevel.choices,
        default=AvailabilityLevel.UNAVAILABLE,
    )

    class Meta:
        """Meta options."""

        unique_together: ClassVar = [["proposal", "user", "datetime"]]
        verbose_name_plural = "Meeting availabilities"
        indexes: ClassVar = [
            models.Index(fields=["proposal", "datetime"]),
            models.Index(fields=["proposal", "datetime", "availability_level"]),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} - {self.get_availability_level_display()} at {self.datetime}"


class MeetingRSVPManager(models.Manager["MeetingRSVP"]):
    """Custom manager for MeetingRSVP."""

    def set_response(self, meeting: Meeting, user: User, response: str) -> MeetingRSVP:
        """Record a member's RSVP for a meeting, replacing any earlier answer.

        When the answer is new or different, the meeting's organizer (the member leading it)
        is notified, unless they are the one answering.

        Args:
            meeting: The meeting being answered.
            user: The member answering.
            response: One of MeetingRSVP.Response values.

        Returns:
            The saved RSVP.

        Raises:
            ValueError: If response is not a valid choice.
        """
        if response not in MeetingRSVP.Response.values:
            msg = f"Invalid RSVP response: {response}"
            raise ValueError(msg)
        previous = self.filter(meeting=meeting, user=user).values_list("response", flat=True).first()
        rsvp, _ = self.update_or_create(meeting=meeting, user=user, defaults={"response": response})
        if previous != response:
            rsvp.notify_organizer(changed=previous is not None)
        return rsvp


class MeetingRSVP(TimestampedModel):
    """A member's answer to whether they will come to a meeting."""

    class Response(models.TextChoices):
        """RSVP response choices."""

        GOING = "going", "Going"
        MAYBE = "maybe", "Maybe"
        NOT_GOING = "not_going", "Can't go"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    meeting = models.ForeignKey(
        Meeting,
        on_delete=models.CASCADE,
        related_name="rsvps",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="meeting_rsvps",
    )
    response = models.CharField(max_length=20, choices=Response.choices)

    objects = MeetingRSVPManager()

    class Meta:  # type: ignore[reportIncompatibleVariableOverride]
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(fields=["meeting", "user"], name="unique_meeting_rsvp_per_user"),
        ]
        verbose_name = "Meeting RSVP"
        verbose_name_plural = "Meeting RSVPs"

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} - {self.get_response_display()} for {self.meeting}"

    def notify_organizer(self, *, changed: bool) -> None:
        """Send the meeting's organizer a notification about this answer.

        Nothing is sent when the organizer answers their own meeting, has left the club, or has turned
        RSVP notifications off in Notification Settings.

        Args:
            changed: True when this replaces a different earlier answer.
        """
        organizer = self.meeting.in_charge_user
        if not organizer.notify_meeting_rsvp or organizer.pk == self.user_id:
            return
        if not self.meeting.book_club.is_member(organizer):
            return
        transaction.on_commit(
            partial(
                notify_user,
                organizer,
                NotificationType.MEETING_RSVP,
                {"rsvp": self, "meeting": self.meeting, "book_club": self.meeting.book_club, "changed": changed},
            )
        )


class PromisedVote(NamedTuple):
    """A poll vote cast on a promise to finish the club's current book.

    kept is True once the member has rated that book. rated_at is when they first rated it, and late is True
    when that rating came after the club's rating window closed. A late rating still keeps the promise.
    """

    user: User
    book: Book
    kept: bool
    rated_at: datetime | None = None
    late: bool = False


def format_rating_number(value: float) -> str:
    """Format a rating number with at most one decimal, rounding halves up (3.75 -> "3.8", 4.0 -> "4")."""
    rounded = Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return str(rounded.quantize(Decimal(1))) if rounded == rounded.to_integral_value() else str(rounded)


# Cyrillic and Greek letters drawn the same as a Latin letter, by Unicode name, with that Latin letter.
# Only clear look-alikes are listed. A word written wholly in Cyrillic or Greek still compares as
# itself against other words in its alphabet, because each letter here maps to a different Latin one.
_LOOK_ALIKES_BY_NAME = {
    "CYRILLIC SMALL LETTER A": "a",
    "CYRILLIC SMALL LETTER ES": "c",
    "CYRILLIC SMALL LETTER KOMI DE": "d",
    "CYRILLIC SMALL LETTER IE": "e",
    "CYRILLIC SMALL LETTER SHHA": "h",
    "CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I": "i",
    "CYRILLIC SMALL LETTER JE": "j",
    "CYRILLIC SMALL LETTER PALOCHKA": "l",
    "CYRILLIC SMALL LETTER O": "o",
    "CYRILLIC SMALL LETTER ER": "p",
    "CYRILLIC SMALL LETTER QA": "q",
    "CYRILLIC SMALL LETTER DZE": "s",
    "CYRILLIC SMALL LETTER WE": "w",
    "CYRILLIC SMALL LETTER HA": "x",
    "CYRILLIC SMALL LETTER U": "y",
    "CYRILLIC CAPITAL LETTER A": "A",
    "CYRILLIC CAPITAL LETTER VE": "B",
    "CYRILLIC CAPITAL LETTER ES": "C",
    "CYRILLIC CAPITAL LETTER IE": "E",
    "CYRILLIC CAPITAL LETTER EN": "H",
    "CYRILLIC CAPITAL LETTER BYELORUSSIAN-UKRAINIAN I": "I",
    "CYRILLIC LETTER PALOCHKA": "I",
    "CYRILLIC CAPITAL LETTER JE": "J",
    "CYRILLIC CAPITAL LETTER KA": "K",
    "CYRILLIC CAPITAL LETTER EM": "M",
    "CYRILLIC CAPITAL LETTER O": "O",
    "CYRILLIC CAPITAL LETTER ER": "P",
    "CYRILLIC CAPITAL LETTER QA": "Q",
    "CYRILLIC CAPITAL LETTER DZE": "S",
    "CYRILLIC CAPITAL LETTER TE": "T",
    "CYRILLIC CAPITAL LETTER WE": "W",
    "CYRILLIC CAPITAL LETTER HA": "X",
    "CYRILLIC CAPITAL LETTER STRAIGHT U": "Y",
    "GREEK SMALL LETTER ALPHA": "a",
    "GREEK SMALL LETTER IOTA": "i",
    "GREEK SMALL LETTER KAPPA": "k",
    "GREEK SMALL LETTER NU": "v",
    "GREEK SMALL LETTER OMICRON": "o",
    "GREEK SMALL LETTER RHO": "p",
    "GREEK SMALL LETTER UPSILON": "u",
    "GREEK SMALL LETTER CHI": "x",
    "GREEK CAPITAL LETTER ALPHA": "A",
    "GREEK CAPITAL LETTER BETA": "B",
    "GREEK CAPITAL LETTER EPSILON": "E",
    "GREEK CAPITAL LETTER ZETA": "Z",
    "GREEK CAPITAL LETTER ETA": "H",
    "GREEK CAPITAL LETTER IOTA": "I",
    "GREEK CAPITAL LETTER KAPPA": "K",
    "GREEK CAPITAL LETTER MU": "M",
    "GREEK CAPITAL LETTER NU": "N",
    "GREEK CAPITAL LETTER OMICRON": "O",
    "GREEK CAPITAL LETTER RHO": "P",
    "GREEK CAPITAL LETTER TAU": "T",
    "GREEK CAPITAL LETTER UPSILON": "Y",
    "GREEK CAPITAL LETTER CHI": "X",
}
LOOK_ALIKE_LETTERS = str.maketrans({unicodedata.lookup(name): latin for name, latin in _LOOK_ALIKES_BY_NAME.items()})
LOOK_ALIKE_WORDS_ERROR = (
    "Two of your words look the same but use letters from different alphabets. Please retype one of them."
)


class JSONArrayLength(models.Func):
    """The number of items in a JSON array column, for database checks on JSON lists.

    SQLite's json_array_length gives 0 for anything that isn't an array; PostgreSQL's
    jsonb_array_length refuses it, so either way a non-list can't pass a length check.
    """

    function = "json_array_length"

    def __init__(self, expression: str) -> None:
        """Count the items of the JSON array in the named field."""
        super().__init__(expression, output_field=models.IntegerField())

    def as_postgresql(
        self, compiler: SQLCompiler, connection: BaseDatabaseWrapper, **extra_context: str
    ) -> tuple[str, Sequence[object]]:
        """Use PostgreSQL's jsonb version (JSONField is jsonb there)."""
        return super().as_sql(compiler, connection, function="jsonb_array_length", **extra_context)


class FieldGuardedQuerySet[ModelT: models.Model](models.QuerySet[ModelT]):
    """A queryset whose bulk writes can't skip the model's checks on some fields.

    update() and bulk_update() write straight to the database without calling clean(), so they refuse
    the guarded fields. bulk_create() runs clean() on each object first. Change those fields with save().
    """

    guarded_fields: ClassVar[frozenset[str]] = frozenset()

    def _refuse_guarded(self, fields: Iterable[str], method: str) -> None:
        if guarded := sorted(self.guarded_fields.intersection(fields)):
            msg = (
                f"{self.model.__name__}.objects.{method}() can't change {', '.join(guarded)}: "
                "it skips the model's checks. Save each object instead."
            )
            raise ValueError(msg)

    def update(self, **kwargs: object) -> int:
        """Update rows, refusing the guarded fields."""
        self._refuse_guarded(kwargs, "update")
        return super().update(**kwargs)

    def bulk_update(self, objs: Iterable[ModelT], fields: Iterable[str], batch_size: int | None = None) -> int:
        """Update rows from objects, refusing the guarded fields."""
        fields = list(fields)
        self._refuse_guarded(fields, "bulk_update")
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs: Iterable[ModelT], *args: object, **kwargs: object) -> list[ModelT]:  # type: ignore[override]
        """Create rows after running each object's clean(), which save() would have run."""
        objs = list(objs)
        for obj in objs:
            obj.clean()
        return super().bulk_create(objs, *args, **kwargs)  # type: ignore[arg-type]


class CustomRatingScaleVersionQuerySet(FieldGuardedQuerySet["CustomRatingScaleVersion"]):
    """Versions are never edited, so bulk writes can't change their words or owner."""

    guarded_fields = frozenset({"words", "user", "user_id", "version"})


class CustomRatingScaleVersionManager(models.Manager["CustomRatingScaleVersion"]):
    """Custom manager for CustomRatingScaleVersion."""

    def current_for(self, user: User) -> CustomRatingScaleVersion | None:
        """Return the newest version of the user's own words, or None if they never made any."""
        return self.filter(user=user).order_by("-version").first()

    def save_words(self, user: User, words: list[str]) -> tuple[CustomRatingScaleVersion, bool]:
        """Save the user's words as their current scale.

        Versions are never edited: changed words make a new version, so ratings made on an older
        version keep the meaning they had. Saving the same words as the current version adds nothing.

        Args:
            user: The member whose scale this is.
            words: The words from worst to best.

        Returns:
            Tuple of (version, created).
        """
        with transaction.atomic():
            # Lock the member's row first, so two saves at once wait in turn instead of both taking one number
            User.objects.select_for_update(no_key=True).filter(pk=user.pk).first()
            current = self.filter(user=user).order_by("-version").first()
            if current is not None and current.words == words:
                return current, False
            number = current.version + 1 if current is not None else 1
            return self.create(user=user, version=number, words=words), True


class CustomRatingScaleVersion(models.Model):
    """One saved version of a member's own rating words, worst first.

    Word number k of n converts to k/n of any other scale: with bad, okay, good, great,
    "good" is 3/4, so 3.75 of 5 stars or 7.5 of 10 points.
    """

    MIN_WORDS = 2
    MAX_WORDS = 10
    MAX_WORD_LENGTH = 30

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="custom_rating_scale_versions",
    )
    version = models.PositiveIntegerField(help_text="1 for the first words saved, then one more for each change")
    words = models.JSONField(help_text="The words from worst to best")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = CustomRatingScaleVersionManager.from_queryset(CustomRatingScaleVersionQuerySet)()

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(fields=["user", "version"], name="unique_custom_rating_scale_version"),
            # clean() checks the words on every save; this keeps a bulk write or a hand edit from storing
            # a word list clubs can't read (MIN_WORDS to MAX_WORDS, kept in step by a test).
            models.CheckConstraint(
                condition=Q(
                    GreaterThanOrEqual(JSONArrayLength("words"), 2),
                    LessThanOrEqual(JSONArrayLength("words"), 10),
                ),
                name="custom_rating_scale_words_count",
            ),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username}'s words v{self.version}: {', '.join(self.words_best_first)}"

    def save(self, *args: object, **kwargs: object) -> None:  # type: ignore[override]
        """Check the words before every save, so no code path can store a scale that clubs can't read."""
        self.clean()
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    def clean(self) -> None:
        """Check the words: 2 to 10 of them, each non-empty text up to 30 characters, no repeats (any case)."""
        super().clean()
        words = self.words
        if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
            raise ValidationError({"words": "Words must be a list of text."})
        if not self.MIN_WORDS <= len(words) <= self.MAX_WORDS:
            raise ValidationError({"words": f"Use {self.MIN_WORDS} to {self.MAX_WORDS} words."})
        if any(not word.strip() or len(word) > self.MAX_WORD_LENGTH for word in words):
            raise ValidationError({"words": f"Each word must be 1 to {self.MAX_WORD_LENGTH} characters."})
        if not all(self.is_visible(word) for word in words):
            raise ValidationError({"words": "Each word needs at least one letter, number or symbol you can see."})
        if len({self.comparable(word) for word in words}) != len(words):
            raise ValidationError({"words": "Each word can only be used once."})
        if self.has_look_alikes(words):
            raise ValidationError({"words": LOOK_ALIKE_WORDS_ERROR})

    @staticmethod
    def tidy(word: str) -> str:
        """Normalize a typed word: invisible and control characters removed, then NFKC, then trimmed.

        Removing first and normalizing last means tidying twice gives the same word as tidying once.
        """
        # Line breaks stay, so the settings page can ask for one word per row instead of joining two words
        kept = "".join(char for char in word if char in "\r\n" or unicodedata.category(char) not in {"Cf", "Cc"})
        return unicodedata.normalize("NFKC", kept).strip()

    @classmethod
    def comparable(cls, word: str) -> str:
        """The form two words are compared in to catch repeats: tidied, in any case."""
        return cls.tidy(word).casefold()

    @classmethod
    def look_alike_key(cls, word: str) -> str:
        """The form two words are compared in to catch ones that only look the same.

        Cyrillic and Greek letters that are drawn like Latin ones count as those Latin letters, so
        "good" typed with a Cyrillic o in it matches "good". Otherwise they would be two rating buttons
        that look identical but mean different things.
        """
        return cls.tidy(word).translate(LOOK_ALIKE_LETTERS).casefold()

    @classmethod
    def has_look_alikes(cls, words: list[str]) -> bool:
        """Whether two of the words look the same but are not the same word (in any case)."""
        return len({cls.look_alike_key(word) for word in words}) != len({cls.comparable(word) for word in words})

    @staticmethod
    def is_visible(word: str) -> bool:
        """Whether a word has a character you can see and no control characters (which databases can refuse)."""
        if any(unicodedata.category(char) == "Cc" for char in word):
            return False
        return any(unicodedata.category(char)[0] in "LNPS" for char in word)

    @property
    def words_best_first(self) -> list[str]:
        """The words in the order members see and enter them: best first.

        Storage stays worst first, so word k of n (k counted from the worst) converts to k/n of a club's scale.
        """
        return list(reversed(self.words))

    def conversions(self, max_value: int) -> list[tuple[str, str]]:
        """Return each word with what it converts to on a club scale of max_value (e.g. ("good", "3.8"))."""
        count = len(self.words)
        return [(word, format_rating_number(step / count * max_value)) for step, word in enumerate(self.words, 1)]


@dataclass(frozen=True)
class RatingScaleSpec:
    """The scale a rating is made on: 5 stars, 10 points, or one version of a member's own words."""

    kind: str
    custom_version: CustomRatingScaleVersion | None = None

    @classmethod
    def for_club(cls, book_club: BookClub) -> RatingScaleSpec:
        """Return the club's own scale (5 stars unless the club picked 10 points)."""
        config = book_club.get_configuration()
        if config is not None and config.rating_scale_type == BookClubConfiguration.RatingScaleType.TEN_POINT:
            return cls(BookClubRating.RatingScale.TEN_POINT)
        return cls(BookClubRating.RatingScale.FIVE_STAR)

    @property
    def is_custom(self) -> bool:
        """Whether this is a member's own words."""
        return self.kind == BookClubRating.RatingScale.CUSTOM

    @property
    def words(self) -> list[str]:
        """The words from worst to best, or an empty list for a number scale."""
        return list(self.custom_version.words) if self.custom_version is not None else []

    @property
    def max_value(self) -> int:
        """The top of the scale: 5, 10, or the number of words."""
        if self.is_custom:
            if self.custom_version is None:
                msg = "A custom rating scale needs a version."
                raise ValueError(msg)
            return len(self.custom_version.words)
        return 10 if self.kind == BookClubRating.RatingScale.TEN_POINT else 5

    def format_value(self, value: float) -> str:
        """Show a value made on this scale: the word for own words, else "4.5/5" or "7/10"."""
        if self.is_custom:
            # Never index with 0 or a negative number (Python would wrap around to the last word)
            return self.words[int(value) - 1] if self.is_valid_value(value) else "?"
        number = int(value) if value == int(value) else value
        return f"{number}/{self.max_value}"

    @property
    def token(self) -> str:
        """A short name for exactly this scale, sent with each rating so a stale page can't save on another scale.

        "five_star" or "ten_point" for numbers, "custom:<version id>" for one version of a member's words.
        """
        if self.is_custom and self.custom_version is not None:
            return f"{self.kind}:{self.custom_version.pk}"
        return self.kind

    def is_valid_value(self, value: float) -> bool:
        """Whether a stored value can be read on this scale (for words: a whole word number from 1 to n)."""
        if not self.is_custom:
            return True
        if self.custom_version is None or value != int(value):
            return False
        return 1 <= int(value) <= len(self.custom_version.words)

    def matches(self, rating: BookClubRating) -> bool:
        """Whether a rating was made on exactly this scale (and, for own words, this version)."""
        version_id = self.custom_version.pk if self.custom_version is not None else None
        return rating.rating_scale == self.kind and rating.custom_scale_version_id == version_id


class SharedRead(NamedTuple):
    """A book two members both rated in a club they share.

    other_rating_visible is False when the club hides ratings until the book closes
    (show_ratings_before_closed off) and the book is still open, so the other
    member's rating must not be shown to the viewer.
    """

    book_club: BookClub
    book: Book
    viewer_rating: BookClubRating
    other_rating: BookClubRating
    other_rating_visible: bool


class BookClubRatingQuerySet(FieldGuardedQuerySet["BookClubRating"]):
    """Bulk writes can't change a rating's scale, its words or whose it is, which clean() checks together."""

    guarded_fields = frozenset(
        {"rating_scale", "custom_scale_version", "custom_scale_version_id", "rated_by_user", "rated_by_user_id"}
    )


class BookClubRatingManager(models.Manager["BookClubRating"]):
    """Custom manager for BookClubRating."""

    def get_queryset(self) -> models.QuerySet[BookClubRating]:
        """Load each rating's own-words version with it, since converting a rating needs its word count."""
        return super().get_queryset().select_related("custom_scale_version")

    def read_together(self, viewer: User, other: User) -> list[SharedRead]:
        """List books both users rated in clubs they both belong to, newest first.

        A pair where both users marked "didn't read" is left out. The other user's
        rating follows the same spoiler rule as the book page: since the viewer has
        rated the book, it is visible once the club allows ratings to be seen
        (show_ratings_before_closed, the book closed, or a meeting on it took place).

        Args:
            viewer: The user looking at the profile.
            other: The user whose profile is being viewed.

        Returns:
            One SharedRead per (club, book) pair, most recently rated first.
        """
        shared_clubs = BookClub.objects.shared_by(viewer, other)
        other_ratings = {
            (r.book_club_id, r.book_id): r for r in self.filter(rated_by_user=other, book_club__in=shared_clubs)
        }
        pairs: list[tuple[BookClubRating, BookClubRating]] = []
        for mine in self.filter(rated_by_user=viewer, book_club__in=shared_clubs).select_related(
            "book", "book_club", "book_club__configuration"
        ):
            theirs = other_ratings.get((mine.book_club_id, mine.book_id))
            if theirs is not None and not (mine.rating is None and theirs.rating is None):
                pairs.append((mine, theirs))
        if not pairs:
            return []

        # Batch the "book closed" and "meeting happened" checks that
        # BookClubConfiguration.are_ratings_visible_for_book would otherwise run per book.
        club_ids = {mine.book_club_id for mine, _ in pairs}
        book_ids = {mine.book_id for mine, _ in pairs}
        closed = set(
            BookClubCurrentBookHistory.objects.filter(
                book_club_id__in=club_ids, book_id__in=book_ids, closed_at__isnull=False
            ).values_list("book_club_id", "book_id")
        )
        met = set(
            Meeting.objects.filter(
                book_club_id__in=club_ids, book_id__in=book_ids, meeting_at__lt=timezone.now()
            ).values_list("book_club_id", "book_id")
        )

        def visible(rating: BookClubRating) -> bool:
            config = rating.book_club.get_configuration()
            if config is None or config.show_ratings_before_closed:
                return True
            key = (rating.book_club_id, rating.book_id)
            return key in closed or key in met

        pairs.sort(key=lambda pair: max(pair[0].created_at, pair[1].created_at), reverse=True)
        return [
            SharedRead(
                book_club=mine.book_club,
                book=mine.book,
                viewer_rating=mine,
                other_rating=theirs,
                other_rating_visible=visible(mine),
            )
            for mine, theirs in pairs
        ]

    def create_or_update_rating(  # noqa: PLR0913
        self,
        book: Book,
        book_club: BookClub,
        user: User,
        rating_value: float,
        rating_scale: str,
        *,
        is_historical: bool = False,
        custom_scale_version: CustomRatingScaleVersion | None = None,
    ) -> tuple[BookClubRating, bool, bool]:
        """Create or update a rating for a book.

        The value is saved exactly as entered, with the scale (and, for a member's own words, the
        version of those words) it was made on. Clubs convert it when they show it.

        Args:
            book: The book to rate.
            book_club: The book club context.
            user: The user providing the rating.
            rating_value: The rating value (for own words, the word's number from 1, worst first).
            rating_scale: The rating scale used (five_star, ten_point or custom).
            is_historical: Whether the rating was added after the book's rating window closed.
            custom_scale_version: The version of the member's own words, for a custom rating.

        Returns:
            Tuple of (rating, created, changed) where:
            - created is True if a new rating was created
            - changed is True if the rating value was modified (False if unchanged)
        """
        is_custom = rating_scale == BookClubRating.RatingScale.CUSTOM
        spec = RatingScaleSpec(rating_scale, custom_scale_version if is_custom else None)
        if is_custom:
            count = spec.max_value  # raises when the version is missing
            if custom_scale_version is not None and custom_scale_version.user_id != user.pk:
                msg = "A rating can only use the rater's own words."
                raise ValidationError({"custom_scale_version": msg})
            if rating_value != int(rating_value) or not 1 <= int(rating_value) <= count:
                msg = f"Rating must be one of the {count} words."
                raise ValidationError({"rating": msg})
        existing = self.filter(book_club=book_club, book=book, rated_by_user=user).first()

        if existing:
            # Check if rating actually changed (convert to float and round to handle Decimal vs float)
            # existing.rating may be None if a progress-only record exists
            same_rating = existing.rating is not None and round(float(existing.rating), 1) == round(
                float(rating_value), 1
            )
            if same_rating and spec.matches(existing) and existing.is_historical == is_historical:
                return (existing, False, False)

            newly_rated = existing.rating is None
            existing.rating = rating_value
            existing.rating_scale = rating_scale
            existing.custom_scale_version = spec.custom_version
            existing.is_historical = is_historical
            if newly_rated:
                # created_at can't stand in for this: a progress-only update creates the row first.
                existing.rated_at = timezone.now()
            existing.save()
            # Log activity for updated rating
            action.send(
                user,
                verb="updated rating for",
                target=book,
                action_object=book_club,
            )
            if newly_rated:
                # A progress-only row just got its first rating value.
                UserSticker.objects.award_for_rating(existing)
            return (existing, False, True)

        rating = self.create(
            book_club=book_club,
            book=book,
            rated_by_user=user,
            rating=rating_value,
            rating_scale=rating_scale,
            custom_scale_version=spec.custom_version,
            is_historical=is_historical,
            rated_at=timezone.now(),
        )
        # Log activity for new rating
        action.send(
            user,
            verb="rated",
            target=book,
            action_object=book_club,
        )
        UserSticker.objects.award_for_rating(rating)
        return (rating, True, True)

    def create_or_update_progress(
        self,
        book: Book,
        book_club: BookClub,
        user: User,
        progress_value: int,
    ) -> tuple[BookClubRating, bool, bool]:
        """Create or update reading progress for a book.

        Args:
            book: The book being read.
            book_club: The book club context.
            user: The user updating their progress.
            progress_value: Reading progress percentage (0-100).

        Returns:
            Tuple of (rating, created, changed) where:
            - created is True if a new record was created
            - changed is True if the progress value was modified (False if unchanged)
        """
        existing = self.filter(book_club=book_club, book=book, rated_by_user=user).first()

        if existing:
            if existing.reading_progress == progress_value:
                return (existing, False, False)

            existing.reading_progress = progress_value
            existing.save()
            return (existing, False, True)

        rating = self.create(
            book_club=book_club,
            book=book,
            rated_by_user=user,
            reading_progress=progress_value,
        )
        return (rating, True, True)


class BookClubRating(models.Model):
    """User rating for a book within a book club.

    Ratings are tied to books while they are current. Members can also add
    historical ratings for books the club already read; those are flagged with
    is_historical so they can be marked in the UI. When rating is set,
    it must be within the valid range for the rating scale (0.5-5.0
    for stars, 0-10 for numeric) with a maximum of one decimal place.
    """

    class RatingScale(models.TextChoices):
        """Rating scale choices for individual ratings."""

        FIVE_STAR = "five_star", "5-Star Scale"
        TEN_POINT = "ten_point", "10-Point Scale"
        CUSTOM = "custom", "Own Words"

    # Rating range constants
    FIVE_STAR_MIN = 0.5
    FIVE_STAR_MAX = 5.0
    TEN_POINT_MIN = 0.0
    TEN_POINT_MAX = 10.0

    book_club = models.ForeignKey(
        "BookClub",
        on_delete=models.CASCADE,
        related_name="ratings",
    )
    book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="book_club_ratings",
    )
    rated_by_user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="ratings_given",
    )
    rating = models.FloatField(
        null=True,
        blank=True,
    )
    rating_scale = models.CharField(
        max_length=20,
        choices=RatingScale.choices,
        default=RatingScale.FIVE_STAR,
        help_text="The scale used for this rating",
    )
    custom_scale_version = models.ForeignKey(
        CustomRatingScaleVersion,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="ratings",
        help_text="For a rating in the member's own words, the version of those words it was made on",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    rated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When the rating value was first set through the app. Empty for progress-only rows, and for "
            "ratings from before stickers until `award_stickers --backfill` copies created_at in."
        ),
    )
    reading_progress = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(100)],
        help_text="User's reading progress as a percentage (0-100)",
    )
    is_historical = models.BooleanField(
        default=False,
        help_text="True if the rating was added after the book's rating window closed",
    )

    objects = BookClubRatingManager.from_queryset(BookClubRatingQuerySet)()

    class Meta:
        """Meta options."""

        unique_together: ClassVar = [["book_club", "book", "rated_by_user"]]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=(Q(rating_scale="custom") & Q(custom_scale_version__isnull=False))
                | (~Q(rating_scale="custom") & Q(custom_scale_version__isnull=True)),
                name="rating_custom_scale_has_version",
            ),
            # A rating in a member's own words is a word number: a whole number from 1 to at most
            # CustomRatingScaleVersion.MAX_WORDS. clean() also checks it against the version's own count,
            # which a database check can't see.
            models.CheckConstraint(
                condition=~Q(rating_scale="custom")
                | Q(rating__isnull=True)
                | Q(rating__gte=1, rating__lte=10, rating=Floor("rating")),
                name="rating_custom_scale_word_number",
            ),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        if self.rating is None:
            return f"{self.rated_by_user.username} didn't read"
        return f"{self.rated_by_user.username}'s rating: {self.rating_display}"

    @property
    def scale(self) -> RatingScaleSpec:
        """The scale this rating was made on."""
        return RatingScaleSpec(self.rating_scale, self.custom_scale_version)

    @property
    def rating_display(self) -> str:
        """Return the rating as the member entered it (e.g. '4.5/5', '8.2/10' or 'good')."""
        if self.rating is None:
            return "Didn't read"
        return self.scale.format_value(self.rating)

    @property
    def max_rating(self) -> int:
        """Return the maximum rating value based on scale (5, 10 or the number of words)."""
        return self.scale.max_value

    def is_on_scale(self, target_scale: str) -> bool:
        """Whether this rating was made on the given club scale ("five_star" or "ten_point")."""
        return self.rating_scale == target_scale

    def display_on_scale(self, target_scale: str) -> str:
        """Return the rating as a club on target_scale shows it.

        A rating made on the club's scale shows as entered. Any other rating shows converted,
        rounded to one decimal for display only (e.g. 'good' of four words -> '3.8/5').
        """
        if self.rating is None:
            return "Didn't read"
        if self.is_on_scale(target_scale):
            return self.rating_display
        normalized = self.normalize_rating(target_scale)
        if normalized is None:
            return "?"
        target_max = 10 if target_scale == self.RatingScale.TEN_POINT else 5
        return f"{format_rating_number(normalized)}/{target_max}"

    def normalize_rating(self, target_scale: str) -> float | None:
        """Normalize this rating to the target scale.

        Converts the rating to an equivalent value on the target scale.
        For example, a 4/5 (five_star) becomes 8/10 (ten_point), and word 3 of a member's
        four words becomes 3.75/5. The result is exact; only display rounds it.

        Args:
            target_scale: The target scale ("five_star" or "ten_point").
                         Accepts both RatingScale and RatingScaleType values.

        Returns:
            The normalized rating value, or None if the original rating is None.
        """
        if self.rating is None:
            return None
        if not self.scale.is_valid_value(self.rating):
            # A word number outside its words can't be converted; leave it out rather than guess
            logger.warning("Rating %s has word number %s outside its words; left out of averages", self.pk, self.rating)
            return None

        source_max = self.max_rating
        target_max = 5 if target_scale == self.RatingScale.FIVE_STAR else 10

        return (self.rating / source_max) * target_max

    def clean(self) -> None:
        """Validate the rating value based on scale."""
        super().clean()
        if self.rating is not None:
            # Check that rating has at most 1 decimal place
            rating_str = str(self.rating)
            if "." in rating_str:
                decimal_places = len(rating_str.split(".")[1])
                if decimal_places > 1:
                    msg = "Rating must have at most one decimal place."
                    raise ValidationError({"rating": msg})

            if self.rating_scale == self.RatingScale.CUSTOM:
                if self.custom_scale_version is None:
                    raise ValidationError({"custom_scale_version": "A rating in your own words needs its words."})
                if self.custom_scale_version.user_id != self.rated_by_user_id:
                    raise ValidationError({"custom_scale_version": "A rating can only use the rater's own words."})
                count = len(self.custom_scale_version.words)
                if self.rating != int(self.rating) or not 1 <= self.rating <= count:
                    msg = f"Rating must be one of the {count} words."
                    raise ValidationError({"rating": msg})

            # Validate range based on scale
            is_five_star = self.rating_scale == self.RatingScale.FIVE_STAR
            is_ten_point = self.rating_scale == self.RatingScale.TEN_POINT

            if is_five_star and (self.rating < self.FIVE_STAR_MIN or self.rating > self.FIVE_STAR_MAX):
                msg = "Rating must be between 0.5 and 5.0 for 5-star scale."
                raise ValidationError({"rating": msg})
            if is_ten_point and (self.rating < self.TEN_POINT_MIN or self.rating > self.TEN_POINT_MAX):
                msg = "Rating must be between 0 and 10 for 10-point scale."
                raise ValidationError({"rating": msg})


class CurrentBookPromise(models.Model):
    """A member's promise to finish a club's current book.

    Clubs can require members to rate the current book before voting. Polls held before the
    meeting would lock out everyone still reading, so a member can promise to finish the book
    instead. The promise counts as a rating of that book for voting eligibility only, and only
    while the book is current. It never counts as a rating anywhere else.
    """

    book_club = models.ForeignKey(
        "BookClub",
        on_delete=models.CASCADE,
        related_name="current_book_promises",
    )
    book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="finish_promises",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="current_book_promises",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options."""

        unique_together: ClassVar = [["book_club", "book", "user"]]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} promised to finish {self.book.title} ({self.book_club.name})"


class RemoveRankingResult(NamedTuple):
    """Result of removing a book from a user's ranking.

    Shared between the per-club and global ranking managers.

    Attributes:
        cancelled_session_book_title: Title of the book whose in-progress comparison
            session was cancelled as a side effect of the removal, or None if no
            session was active.
    """

    cancelled_session_book_title: str | None


class BookComparisonManager(models.Manager["BookComparison"]):
    """Custom manager for BookComparison."""

    def for_user_in_club(self, user: User, book_club: BookClub) -> models.QuerySet[BookComparison]:
        """Get all comparisons for a user in a specific book club."""
        return self.filter(user=user, book_club=book_club)

    def get_comparison(
        self,
        user: User,
        book_club: BookClub,
        book_a: Book,
        book_b: Book,
    ) -> BookComparison | None:
        """Get an existing comparison between two books, if any.

        Returns the comparison regardless of which book was winner/loser.
        """
        return (
            self.filter(
                user=user,
                book_club=book_club,
            )
            .filter(Q(winner=book_a, loser=book_b) | Q(winner=book_b, loser=book_a))
            .first()
        )

    def record_comparison(
        self,
        user: User,
        book_club: BookClub,
        winner: Book,
        loser: Book,
    ) -> tuple[BookComparison, bool]:
        """Record a pairwise comparison result.

        Returns (comparison, created). If comparison already exists, updates it.
        """
        existing = self.get_comparison(user, book_club, winner, loser)

        if existing:
            if existing.winner == winner:
                return (existing, False)
            # Reverse the comparison
            existing.winner = winner
            existing.loser = loser
            existing.compared_at = timezone.now()
            existing.save()
            return (existing, False)

        comparison = self.create(
            user=user,
            book_club=book_club,
            winner=winner,
            loser=loser,
        )
        return (comparison, True)


class BookComparison(models.Model):
    """A single pairwise comparison result between two books.

    Records which book the user preferred when presented with a choice.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        "BookClub",
        on_delete=models.CASCADE,
        related_name="book_comparisons",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="book_comparisons",
    )
    winner = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="comparison_wins",
        help_text="The book the user preferred",
    )
    loser = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="comparison_losses",
        help_text="The book the user did not prefer",
    )
    compared_at = models.DateTimeField(auto_now_add=True)

    objects = BookComparisonManager()

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.CheckConstraint(
                condition=~Q(winner=F("loser")),
                name="winner_not_equal_loser",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["book_club", "user"]),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username}: {self.winner.title} > {self.loser.title}"


class _TarjanState:
    """Mutable state threaded through one run of the iterative Tarjan SCC search."""

    def __init__(self) -> None:
        self.index_of: dict[UUID, int] = {}
        self.lowlink: dict[UUID, int] = {}
        self.on_stack: set[UUID] = set()
        self.node_stack: list[UUID] = []
        self.components: list[list[UUID]] = []
        self.next_index = 0


def _tarjan_push(node: UUID, state: _TarjanState) -> None:
    """Push a newly discovered node onto the Tarjan search state."""
    state.index_of[node] = state.next_index
    state.lowlink[node] = state.next_index
    state.next_index += 1
    state.node_stack.append(node)
    state.on_stack.add(node)


def _tarjan_advance(
    node: UUID,
    successors: Iterator[UUID],
    state: _TarjanState,
) -> UUID | None:
    """Consume `successors` up to (and including) the next unvisited node, if any.

    Args:
        node: The node whose outgoing edges are being walked.
        successors: The (stateful, partially-consumed) iterator of `node`'s successors.
        state: The shared Tarjan search state, updated in place.

    Returns:
        A newly discovered successor to descend into, or None once every
        remaining successor has already been indexed (i.e. `node` is finished).
    """
    for successor in successors:
        if successor not in state.index_of:
            _tarjan_push(successor, state)
            return successor
        if successor in state.on_stack:
            state.lowlink[node] = min(state.lowlink[node], state.index_of[successor])
    return None


def _tarjan_pop_component(root: UUID, state: _TarjanState) -> list[UUID]:
    """Pop `root`'s finished strongly connected component off the node stack."""
    component: list[UUID] = []
    while True:
        member = state.node_stack.pop()
        state.on_stack.discard(member)
        component.append(member)
        if member == root:
            return component


def _tarjan_visit(start: UUID, edges: dict[UUID, set[UUID]], state: _TarjanState) -> None:
    """Run one iterative Tarjan DFS from `start`, appending finished SCCs to `state`.

    Iterative so a long chain of one-way comparisons -- exactly what
    binary-search ranking insertion produces -- can't overflow Python's
    recursion limit the way a textbook recursive DFS would.
    """
    call_stack: list[tuple[UUID, Iterator[UUID]]] = [(start, iter(edges.get(start, ())))]
    _tarjan_push(start, state)

    while call_stack:
        node, successors = call_stack[-1]
        child = _tarjan_advance(node, successors, state)
        if child is not None:
            call_stack.append((child, iter(edges.get(child, ()))))
            continue

        call_stack.pop()
        if call_stack:
            parent = call_stack[-1][0]
            state.lowlink[parent] = min(state.lowlink[parent], state.lowlink[node])
        if state.lowlink[node] == state.index_of[node]:
            state.components.append(_tarjan_pop_component(node, state))


def _strongly_connected_components(nodes: set[UUID], edges: dict[UUID, set[UUID]]) -> list[list[UUID]]:
    """Compute strongly connected components of a directed graph via iterative Tarjan.

    Args:
        nodes: Every node in the graph, including nodes with no outgoing edges.
        edges: Adjacency list mapping a node to the set of nodes it points to.

    Returns:
        Components in an order where each component appears only after every
        other component it has an edge into -- i.e. reverse topological order
        of the condensation DAG. That's the order a bottom-up DP over the
        condensation needs to process them in.
    """
    state = _TarjanState()
    for start in nodes:
        if start not in state.index_of:
            _tarjan_visit(start, edges, state)
    return state.components


def _score_transitive_wins(books: set[UUID], wins: dict[UUID, set[UUID]]) -> dict[UUID, int]:
    """Score each book by how many books it beat, directly or transitively.

    This mirrors what a naive recursive "count books beaten directly or
    indirectly" walk computes, but runs in O(V+E) instead of being
    exponential in the presence of reconverging paths (a book that can be
    reached from the root via several different chains of wins used to be
    re-counted once per chain).

    The graph is condensed into strongly connected components first so that
    cycles -- which arise from contradictory comparisons, e.g. A>B, B>C, C>A
    -- terminate instead of being walked forever. An edge that stays inside a
    single component contributes exactly 1, mirroring how the naive walk
    stopped (with a score contribution of 0) the moment it revisited a node
    already on its current path; an edge crossing to a different component
    contributes 1 plus that component's already-memoised score.

    Args:
        books: All book ids to score.
        wins: Adjacency list mapping a book id to the set of book ids it beat.

    Returns:
        A mapping of book id to its dominance score.
    """
    components = _strongly_connected_components(books, wins)
    component_of: dict[UUID, int] = {}
    for component_id, component in enumerate(components):
        for book in component:
            component_of[book] = component_id

    # `components` is ordered so that every component a book can reach is
    # scored before the book itself, so `scores[beaten]` below is always
    # already populated by the time it's read.
    scores: dict[UUID, int] = {}
    for component_id, component in enumerate(components):
        for book in component:
            score = 0
            for beaten in wins.get(book, ()):
                score += 1 if component_of[beaten] == component_id else 1 + scores[beaten]
            scores[book] = score

    return scores


class BookRankingManager(models.Manager["BookRanking"]):
    """Custom manager for BookRanking."""

    def get_user_ranking(self, user: User, book_club: BookClub) -> list[BookRanking]:
        """Get user's complete ranking for a book club, ordered by position."""
        return list(self.filter(user=user, book_club=book_club).select_related("book").order_by("position"))

    def remove_book(self, user: User, book_club: BookClub, book: Book) -> RemoveRankingResult:
        """Remove a book from a user's ranking and re-compact remaining positions.

        Deletes the book's comparison rows and ranking entry, cancels any
        in-progress comparison session for a *different* book (its binary search
        bounds are indices into the ranking list, which removal shrinks out from
        under it), and re-compacts the remaining rankings to a contiguous
        1..n-1 sequence, preserving their relative order.

        A thin wrapper around `remove_books` for the single-book case.

        Args:
            user: The ranking owner.
            book_club: The book club the ranking belongs to.
            book: The book to remove from the ranking.

        Returns:
            A RemoveRankingResult noting whether an in-progress session for a
            different book was cancelled as a side effect.
        """
        return self.remove_books(user, book_club, [book])

    def remove_books(self, user: User, book_club: BookClub, books: Iterable[Book]) -> RemoveRankingResult:
        """Remove multiple books from a user's ranking and re-compact remaining positions.

        Deletes the books' comparison rows and ranking entries in bulk, cancels
        any in-progress comparison session (its binary search bounds are indices
        into the ranking list, which removal shrinks out from under it), and
        re-compacts the remaining rankings to a contiguous 1..n sequence,
        preserving their relative order.

        The re-compaction is done as a two-phase position update -- first shifting
        every surviving row into a non-colliding range, then setting the final
        1..n values -- because a single-pass update cannot guarantee the database
        applies row updates in list order, which can transiently violate the
        unique (book_club, user, position) constraint.

        Args:
            user: The ranking owner.
            book_club: The book club the ranking belongs to.
            books: The books to remove from the ranking.

        Returns:
            A RemoveRankingResult noting whether an in-progress session was
            cancelled as a side effect. If `books` is empty, this is a no-op
            and the session is never cancelled, since nothing changed.
        """
        books = list(books)
        if not books:
            return RemoveRankingResult(cancelled_session_book_title=None)

        with transaction.atomic():
            BookComparison.objects.filter(
                Q(winner__in=books) | Q(loser__in=books),
                user=user,
                book_club=book_club,
            ).delete()

            cancelled_session_book_title: str | None = None
            session = ComparisonSession.objects.filter(
                user=user,
                book_club=book_club,
                completed_at__isnull=True,
            ).first()
            if session is not None:
                cancelled_session_book_title = session.book_to_rank.title
                BookComparison.objects.filter(
                    Q(winner=session.book_to_rank) | Q(loser=session.book_to_rank),
                    user=user,
                    book_club=book_club,
                    compared_at__gte=session.created_at,
                ).delete()
                session.delete()

            self.filter(user=user, book_club=book_club, book__in=books).delete()

            remaining = list(self.filter(user=user, book_club=book_club).order_by("position"))

            # Phase 1: shift into a non-colliding range so phase 2 can never collide
            # with a not-yet-updated row's current position.
            position_shift = 100_000
            for ranking in remaining:
                ranking.position += position_shift
            self.bulk_update(remaining, ["position"])

            # Phase 2: assign the final contiguous 1..n values, in order.
            for new_position, ranking in enumerate(remaining, start=1):
                ranking.position = new_position
            self.bulk_update(remaining, ["position"])

        return RemoveRankingResult(cancelled_session_book_title=cancelled_session_book_title)

    def insert_at_position(self, user: User, book_club: BookClub, book: Book, position: int) -> BookRanking:
        """Insert a book into a user's ranking at a specific position, shifting later rows down.

        Used by the comparison-completion flow (see `ComparisonSession.get_final_position`)
        to place the newly-ranked book exactly where the binary search determined it
        belongs, instead of discarding every position and re-deriving the whole list
        from the comparison graph via `rebuild_from_comparisons`.

        `position` is clamped into the valid `1..n+1` range, where `n` is the user's
        current ranking count, so an out-of-range value can never corrupt the list.

        The shift is done as a two-phase position update -- first moving every
        affected row into a non-colliding range, then setting its final value --
        because a single-pass update cannot guarantee the database applies row
        updates in list order, which can transiently violate the unique
        (book_club, user, position) constraint.

        Args:
            user: The ranking owner.
            book_club: The book club the ranking belongs to.
            book: The book to insert.
            position: The desired 1-indexed position for the book.

        Returns:
            The created BookRanking row.
        """
        with transaction.atomic():
            count = self.filter(user=user, book_club=book_club).count()
            target = max(1, min(position, count + 1))

            affected = list(self.filter(user=user, book_club=book_club, position__gte=target).order_by("position"))

            # Phase 1: shift into a non-colliding range so phase 2 can never collide
            # with a not-yet-updated row's current position.
            position_shift = 100_000
            for ranking in affected:
                ranking.position += position_shift
            self.bulk_update(affected, ["position"])

            # Phase 2: assign the final values, each one position higher than before.
            for ranking in affected:
                ranking.position -= position_shift - 1
            self.bulk_update(affected, ["position"])

            return self.create(user=user, book_club=book_club, book=book, position=target)

    def rebuild_from_comparisons(self, user: User, book_club: BookClub) -> list[BookRanking]:
        """Rebuild rankings from comparison data using topological sort.

        This recomputes positions based on all recorded comparisons.

        No longer on the ranking hot path -- comparison-session completion now
        inserts the newly-ranked book directly at its searched position via
        `insert_at_position`. Retained as an on-demand repair/backfill tool for
        reconstructing a ranking from comparison history if positions are ever
        corrupted.
        """
        comparisons = BookComparison.objects.for_user_in_club(user, book_club)

        # Build adjacency list (book -> books it beat)
        wins: dict[UUID, set[UUID]] = defaultdict(set)
        all_books: set[UUID] = set()

        for comp in comparisons:
            wins[comp.winner_id].add(comp.loser_id)
            all_books.add(comp.winner_id)
            all_books.add(comp.loser_id)

        if not all_books:
            return []

        # Existing positions are used to break ties deterministically (see
        # _topological_sort) so contradictory comparison data settles into a
        # stable order across rebuilds instead of jittering.
        positions = dict(self.filter(user=user, book_club=book_club).values_list("book_id", "position"))

        # Topological sort to determine ranking
        sorted_books = self._topological_sort(all_books, wins, positions)

        # Update rankings in database
        with transaction.atomic():
            self.filter(user=user, book_club=book_club).delete()
            rankings = [
                BookRanking(
                    user=user,
                    book_club=book_club,
                    book_id=book_id,
                    position=position,
                )
                for position, book_id in enumerate(sorted_books, start=1)
            ]
            self.bulk_create(rankings)

        return self.get_user_ranking(user, book_club)

    def _topological_sort(
        self,
        books: set[UUID],
        wins: dict[UUID, set[UUID]],
        positions: dict[UUID, int],
    ) -> list[UUID]:
        """Sort books by win relationships using modified topological sort.

        Args:
            books: All book ids appearing in `wins`.
            wins: Adjacency list mapping a book id to the set of book ids it beat.
            positions: The user's current ranking position for each book id,
                used as a stable tie-break for books with equal scores so
                that contradictory comparison data (a cycle) settles into a
                stable order across rebuilds instead of jittering. Books with
                no existing position sort after those that have one.

        Returns:
            Book ids sorted by dominance score (books that beat more books,
            directly or transitively, rank higher), descending.
        """
        # Calculate "dominance score" - books that beat more books rank higher
        scores = _score_transitive_wins(books, wins)

        # Sort by score descending; ties broken by current position (books without
        # an existing position sort last), then by book id for full determinism.
        return sorted(
            books,
            key=lambda b: (-scores[b], b not in positions, positions.get(b, 0), str(b)),
        )


class BookRanking(models.Model):
    """Cached ranking position for a book in a user's personal list.

    Derived from pairwise comparisons. The position represents the
    ordinal rank (1 = top, highest rated).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        "BookClub",
        on_delete=models.CASCADE,
        related_name="book_rankings",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="book_rankings",
    )
    book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="rankings",
    )
    position = models.PositiveIntegerField(help_text="Ranking position (1 = top rated)")
    updated_at = models.DateTimeField(auto_now=True)

    objects = BookRankingManager()

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["book_club", "user", "book"],
                name="unique_user_book_ranking",
            ),
            models.UniqueConstraint(
                fields=["book_club", "user", "position"],
                name="unique_user_position",
            ),
        ]
        ordering: ClassVar = ["position"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} #{self.position}: {self.book.title}"

    @property
    def derived_score(self) -> float:
        """Calculate a 0-10 score based on position.

        Top book = 10.0, subsequent books scaled relative to total.
        """
        total = BookRanking.objects.filter(user=self.user, book_club=self.book_club).count()

        if total <= 1:
            return 10.0

        # Linear scale: position 1 = 10, last position = 0
        return 10.0 * (total - self.position) / (total - 1)


class ComparisonSession(models.Model):
    """Tracks an in-progress comparison session for placing a new book.

    Uses binary search logic to efficiently find the right position with
    O(log n) comparisons.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book_club = models.ForeignKey(
        "BookClub",
        on_delete=models.CASCADE,
        related_name="comparison_sessions",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="comparison_sessions",
    )
    book_to_rank = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="comparison_sessions",
    )
    # Binary search state stored as JSON
    search_state = models.JSONField(
        default=dict,
        help_text="Stores low/high bounds and comparison history for binary search",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["book_club", "user", "book_to_rank"],
                condition=Q(completed_at__isnull=True),
                name="one_active_session_per_book",
            ),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        status = "active" if self.completed_at is None else "completed"
        return f"{self.user.username} ranking {self.book_to_rank.title} ({status})"

    def get_next_comparison_book(self) -> Book | None:
        """Get the next book to compare against using binary search logic."""
        rankings = BookRanking.objects.get_user_ranking(self.user, self.book_club)

        if not rankings:
            return None  # No comparisons needed, first book

        state = self.search_state
        low = state.get("low", 0)
        high = state.get("high", len(rankings) - 1)

        if low > high:
            return None  # Search complete

        mid = (low + high) // 2
        return rankings[mid].book

    def record_result(self, *, preferred_new_book: bool) -> bool:
        """Record comparison result and update search bounds.

        Args:
            preferred_new_book: True if user preferred the new book over comparison book

        Returns:
            True if more comparisons needed, False if placement is determined.
        """
        rankings = BookRanking.objects.get_user_ranking(self.user, self.book_club)
        state = self.search_state
        low = state.get("low", 0)
        high = state.get("high", len(rankings) - 1)

        if preferred_new_book:
            # New book is better, search in upper half (lower positions = better)
            state["high"] = (low + high) // 2 - 1
        else:
            # Existing book is better, search in lower half
            state["low"] = (low + high) // 2 + 1

        self.search_state = state
        self.save()

        return state["low"] <= state["high"]

    def get_final_position(self) -> int:
        """Get the final position for the book after comparisons complete.

        Returns:
            The position (1-indexed) where the book should be inserted.
        """
        state = self.search_state
        return state.get("low", 0) + 1


# =============================================================================
# Global Ranking Models (cross-club personal rankings)
# =============================================================================


class GlobalBookComparisonManager(models.Manager["GlobalBookComparison"]):
    """Custom manager for GlobalBookComparison."""

    def for_user(self, user: User) -> models.QuerySet[GlobalBookComparison]:
        """Get all global comparisons for a user."""
        return self.filter(user=user)

    def get_comparison(
        self,
        user: User,
        book_a: Book,
        book_b: Book,
    ) -> GlobalBookComparison | None:
        """Get an existing comparison between two books, if any.

        Returns the comparison regardless of which book was winner/loser.
        """
        return self.filter(user=user).filter(Q(winner=book_a, loser=book_b) | Q(winner=book_b, loser=book_a)).first()

    def record_comparison(
        self,
        user: User,
        winner: Book,
        loser: Book,
    ) -> tuple[GlobalBookComparison, bool]:
        """Record a pairwise comparison result.

        Returns (comparison, created). If comparison already exists, updates it.
        """
        existing = self.get_comparison(user, winner, loser)

        if existing:
            if existing.winner == winner:
                return (existing, False)
            # Reverse the comparison
            existing.winner = winner
            existing.loser = loser
            existing.compared_at = timezone.now()
            existing.save()
            return (existing, False)

        comparison = self.create(
            user=user,
            winner=winner,
            loser=loser,
        )
        return (comparison, True)


class GlobalBookComparison(models.Model):
    """A single pairwise comparison result between two books for global ranking.

    Records which book the user preferred when presented with a choice.
    This is separate from per-club comparisons and allows ranking across all clubs.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="global_book_comparisons",
    )
    winner = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="global_comparison_wins",
        help_text="The book the user preferred",
    )
    loser = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="global_comparison_losses",
        help_text="The book the user did not prefer",
    )
    compared_at = models.DateTimeField(auto_now_add=True)

    objects = GlobalBookComparisonManager()

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.CheckConstraint(
                condition=~Q(winner=F("loser")),
                name="global_winner_not_equal_loser",
            ),
        ]
        indexes: ClassVar = [
            models.Index(fields=["user"]),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} (global): {self.winner.title} > {self.loser.title}"


class GlobalBookRankingManager(models.Manager["GlobalBookRanking"]):
    """Custom manager for GlobalBookRanking."""

    def get_user_ranking(self, user: User) -> list[GlobalBookRanking]:
        """Get user's complete global ranking, ordered by position."""
        return list(self.filter(user=user).select_related("book").order_by("position"))

    def remove_book(self, user: User, book: Book) -> RemoveRankingResult:
        """Remove a book from a user's global ranking and re-compact remaining positions.

        Deletes the book's comparison rows and ranking entry, cancels any
        in-progress global comparison session for a *different* book (its binary
        search bounds are indices into the ranking list, which removal shrinks out
        from under it), and re-compacts the remaining rankings to a contiguous
        1..n-1 sequence, preserving their relative order.

        A thin wrapper around `remove_books` for the single-book case.

        Args:
            user: The ranking owner.
            book: The book to remove from the ranking.

        Returns:
            A RemoveRankingResult noting whether an in-progress session for a
            different book was cancelled as a side effect.
        """
        return self.remove_books(user, [book])

    def remove_books(self, user: User, books: Iterable[Book]) -> RemoveRankingResult:
        """Remove multiple books from a user's global ranking and re-compact remaining positions.

        Deletes the books' comparison rows and ranking entries in bulk, cancels
        any in-progress global comparison session (its binary search bounds are
        indices into the ranking list, which removal shrinks out from under it),
        and re-compacts the remaining rankings to a contiguous 1..n sequence,
        preserving their relative order.

        The re-compaction is done as a two-phase position update -- first shifting
        every surviving row into a non-colliding range, then setting the final
        1..n values -- because a single-pass update cannot guarantee the database
        applies row updates in list order, which can transiently violate the
        unique (user, position) constraint.

        Args:
            user: The ranking owner.
            books: The books to remove from the ranking.

        Returns:
            A RemoveRankingResult noting whether an in-progress session was
            cancelled as a side effect. If `books` is empty, this is a no-op
            and the session is never cancelled, since nothing changed.
        """
        books = list(books)
        if not books:
            return RemoveRankingResult(cancelled_session_book_title=None)

        with transaction.atomic():
            GlobalBookComparison.objects.filter(
                Q(winner__in=books) | Q(loser__in=books),
                user=user,
            ).delete()

            cancelled_session_book_title: str | None = None
            session = GlobalComparisonSession.objects.filter(
                user=user,
                completed_at__isnull=True,
            ).first()
            if session is not None:
                cancelled_session_book_title = session.book_to_rank.title
                GlobalBookComparison.objects.filter(
                    Q(winner=session.book_to_rank) | Q(loser=session.book_to_rank),
                    user=user,
                    compared_at__gte=session.created_at,
                ).delete()
                session.delete()

            self.filter(user=user, book__in=books).delete()

            remaining = list(self.filter(user=user).order_by("position"))

            # Phase 1: shift into a non-colliding range so phase 2 can never collide
            # with a not-yet-updated row's current position.
            position_shift = 100_000
            for ranking in remaining:
                ranking.position += position_shift
            self.bulk_update(remaining, ["position"])

            # Phase 2: assign the final contiguous 1..n values, in order.
            for new_position, ranking in enumerate(remaining, start=1):
                ranking.position = new_position
            self.bulk_update(remaining, ["position"])

        return RemoveRankingResult(cancelled_session_book_title=cancelled_session_book_title)

    def insert_at_position(self, user: User, book: Book, position: int) -> GlobalBookRanking:
        """Insert a book into a user's global ranking at a specific position, shifting later rows down.

        Used by the comparison-completion flow (see `GlobalComparisonSession.get_final_position`)
        to place the newly-ranked book exactly where the binary search determined it
        belongs, instead of discarding every position and re-deriving the whole list
        from the comparison graph via `rebuild_from_comparisons`.

        `position` is clamped into the valid `1..n+1` range, where `n` is the user's
        current ranking count, so an out-of-range value can never corrupt the list.

        The shift is done as a two-phase position update -- first moving every
        affected row into a non-colliding range, then setting its final value --
        because a single-pass update cannot guarantee the database applies row
        updates in list order, which can transiently violate the unique
        (user, position) constraint.

        Args:
            user: The ranking owner.
            book: The book to insert.
            position: The desired 1-indexed position for the book.

        Returns:
            The created GlobalBookRanking row.
        """
        with transaction.atomic():
            count = self.filter(user=user).count()
            target = max(1, min(position, count + 1))

            affected = list(self.filter(user=user, position__gte=target).order_by("position"))

            # Phase 1: shift into a non-colliding range so phase 2 can never collide
            # with a not-yet-updated row's current position.
            position_shift = 100_000
            for ranking in affected:
                ranking.position += position_shift
            self.bulk_update(affected, ["position"])

            # Phase 2: assign the final values, each one position higher than before.
            for ranking in affected:
                ranking.position -= position_shift - 1
            self.bulk_update(affected, ["position"])

            return self.create(user=user, book=book, position=target)

    def rebuild_from_comparisons(self, user: User) -> list[GlobalBookRanking]:
        """Rebuild rankings from comparison data using topological sort.

        This recomputes positions based on all recorded global comparisons.

        No longer on the ranking hot path -- comparison-session completion now
        inserts the newly-ranked book directly at its searched position via
        `insert_at_position`. Retained as an on-demand repair/backfill tool for
        reconstructing a ranking from comparison history if positions are ever
        corrupted.
        """
        comparisons = GlobalBookComparison.objects.for_user(user)

        # Build adjacency list (book -> books it beat)
        wins: dict[UUID, set[UUID]] = defaultdict(set)
        all_books: set[UUID] = set()

        for comp in comparisons:
            wins[comp.winner_id].add(comp.loser_id)
            all_books.add(comp.winner_id)
            all_books.add(comp.loser_id)

        if not all_books:
            return []

        # Existing positions are used to break ties deterministically (see
        # _topological_sort) so contradictory comparison data settles into a
        # stable order across rebuilds instead of jittering.
        positions = dict(self.filter(user=user).values_list("book_id", "position"))

        # Topological sort to determine ranking
        sorted_books = self._topological_sort(all_books, wins, positions)

        # Update rankings in database
        with transaction.atomic():
            self.filter(user=user).delete()
            rankings = [
                GlobalBookRanking(
                    user=user,
                    book_id=book_id,
                    position=position,
                )
                for position, book_id in enumerate(sorted_books, start=1)
            ]
            self.bulk_create(rankings)

        return self.get_user_ranking(user)

    def _topological_sort(
        self,
        books: set[UUID],
        wins: dict[UUID, set[UUID]],
        positions: dict[UUID, int],
    ) -> list[UUID]:
        """Sort books by win relationships using modified topological sort.

        Args:
            books: All book ids appearing in `wins`.
            wins: Adjacency list mapping a book id to the set of book ids it beat.
            positions: The user's current ranking position for each book id,
                used as a stable tie-break for books with equal scores so
                that contradictory comparison data (a cycle) settles into a
                stable order across rebuilds instead of jittering. Books with
                no existing position sort after those that have one.

        Returns:
            Book ids sorted by dominance score (books that beat more books,
            directly or transitively, rank higher), descending.
        """
        # Calculate "dominance score" - books that beat more books rank higher
        scores = _score_transitive_wins(books, wins)

        # Sort by score descending; ties broken by current position (books without
        # an existing position sort last), then by book id for full determinism.
        return sorted(
            books,
            key=lambda b: (-scores[b], b not in positions, positions.get(b, 0), str(b)),
        )


class GlobalBookRanking(models.Model):
    """Cached ranking position for a book in a user's global personal list.

    Derived from pairwise comparisons across all clubs.
    The position represents the ordinal rank (1 = top, highest rated).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="global_book_rankings",
    )
    book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="global_rankings",
    )
    position = models.PositiveIntegerField(help_text="Ranking position (1 = top rated)")
    updated_at = models.DateTimeField(auto_now=True)

    objects = GlobalBookRankingManager()

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["user", "book"],
                name="unique_global_user_book_ranking",
            ),
            models.UniqueConstraint(
                fields=["user", "position"],
                name="unique_global_user_position",
            ),
        ]
        ordering: ClassVar = ["position"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username} (global) #{self.position}: {self.book.title}"

    @property
    def derived_score(self) -> float:
        """Calculate a 0-10 score based on position.

        Top book = 10.0, subsequent books scaled relative to total.
        """
        total = GlobalBookRanking.objects.filter(user=self.user).count()

        if total <= 1:
            return 10.0

        # Linear scale: position 1 = 10, last position = 0
        return 10.0 * (total - self.position) / (total - 1)


class GlobalComparisonSession(models.Model):
    """Tracks an in-progress global comparison session for placing a new book.

    Uses binary search logic to efficiently find the right position with
    O(log n) comparisons. Separate from per-club sessions.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="global_comparison_sessions",
    )
    book_to_rank = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="global_comparison_sessions",
    )
    # Binary search state stored as JSON
    search_state = models.JSONField(
        default=dict,
        help_text="Stores low/high bounds and comparison history for binary search",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["user", "book_to_rank"],
                condition=Q(completed_at__isnull=True),
                name="one_active_global_session_per_book",
            ),
        ]

    def __str__(self) -> str:
        """Return string representation."""
        status = "active" if self.completed_at is None else "completed"
        return f"{self.user.username} (global) ranking {self.book_to_rank.title} ({status})"

    def get_next_comparison_book(self) -> Book | None:
        """Get the next book to compare against using binary search logic."""
        rankings = GlobalBookRanking.objects.get_user_ranking(self.user)

        if not rankings:
            return None  # No comparisons needed, first book

        state = self.search_state
        low = state.get("low", 0)
        high = state.get("high", len(rankings) - 1)

        if low > high:
            return None  # Search complete

        mid = (low + high) // 2
        return rankings[mid].book

    def record_result(self, *, preferred_new_book: bool) -> bool:
        """Record comparison result and update search bounds.

        Args:
            preferred_new_book: True if user preferred the new book over comparison book

        Returns:
            True if more comparisons needed, False if placement is determined.
        """
        rankings = GlobalBookRanking.objects.get_user_ranking(self.user)
        state = self.search_state
        low = state.get("low", 0)
        high = state.get("high", len(rankings) - 1)

        if preferred_new_book:
            # New book is better, search in upper half (lower positions = better)
            state["high"] = (low + high) // 2 - 1
        else:
            # Existing book is better, search in lower half
            state["low"] = (low + high) // 2 + 1

        self.search_state = state
        self.save()

        return state["low"] <= state["high"]

    def get_final_position(self) -> int:
        """Get the final position for the book after comparisons complete.

        Returns:
            The position (1-indexed) where the book should be inserted.
        """
        state = self.search_state
        return state.get("low", 0) + 1


class GoblinFedBook(models.Model):
    """Tracks books that have been fed to a user's pet goblin.

    When a user rates a book, it becomes available to "feed" to their goblin.
    Feeding the goblin moves the book from available to eaten, growing the goblin.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="goblin_fed_books",
    )
    book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        related_name="goblin_fed_by",
    )
    fed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options."""

        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["user", "book"],
                name="unique_goblin_user_book",
            ),
        ]
        ordering: ClassVar = ["-fed_at"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username}'s goblin ate {self.book.title}"


class GoblinProfile(models.Model):
    """Stores a user's pet goblin profile, including its name."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="goblin_profile",
    )
    name = models.CharField(max_length=50, default="Goblin")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username}'s goblin: {self.name}"


class UserStickerManager(models.Manager["UserSticker"]):
    """Award rules for stickers (#488).

    Every award goes through ``dedupe_key``, a unique string that names the one slot a
    sticker can fill. That keeps awards idempotent on SQLite and Postgres alike (both
    treat NULLs as distinct in a plain unique constraint, so ``book`` can't be part of it).

    Key shapes:
        - ``first_rating:{club}:{book}``: one winner per club book.
        - ``streak_{n}:{club}:{user}``: earned once per tier per club, never re-earned.
    """

    def earned_since(self, user: User, book_club: BookClub, since: datetime) -> models.QuerySet[UserSticker]:
        """Stickers the member earned in the club at or after ``since``, oldest first (to tell them on the page)."""
        return self.filter(user=user, book_club=book_club, awarded_at__gte=since).order_by("awarded_at", "pk")

    def award_for_rating(
        self,
        rating: BookClubRating,
        *,
        awarded_at: datetime | None = None,
        announce: bool = True,
    ) -> list[UserSticker]:
        """Evaluate the sticker rules for a rating that just got its value.

        Both rules only look at ratings stamped at or before this rating's ``rated_at``,
        so replaying ratings in ``rated_at`` order (the backfill) awards the same stickers
        at the same moments as live play would have. Rated rows with no ``rated_at`` predate
        stickers, so they count as earlier. Late ratings (``is_historical``) earn nothing.

        Args:
            rating: The rating that was just created or first given a value.
            awarded_at: When to record the award. Defaults to now; the backfill pins it
                to the rating's ``rated_at``.
            announce: Whether to log a club feed entry and send a push for new awards.

        Returns:
            The stickers newly awarded by this rating (empty if none).
        """
        # Late ratings added after a book closed (#506) earn nothing, so they can't be used to game stickers.
        if rating.rating is None or rating.rated_at is None or rating.is_historical:
            return []

        awarded_at = awarded_at or timezone.now()
        awarded: list[UserSticker] = []

        first = self._award_first_rating(rating, awarded_at)
        if first is not None:
            awarded.append(first)
        awarded.extend(self._award_streaks(rating, awarded_at))

        if announce:
            for sticker in awarded:
                sticker.announce()
        return awarded

    def _award(
        self,
        rating: BookClubRating,
        *,
        slug: str,
        dedupe_key: str,
        book: Book | None,
        awarded_at: datetime,
    ) -> UserSticker | None:
        """Create a sticker for the rater under an unused dedupe key; return None if it was taken."""
        sticker, created = self.get_or_create(
            dedupe_key=dedupe_key,
            defaults={
                "sticker": slug,
                "user": rating.rated_by_user,
                "book_club": rating.book_club,
                "book": book,
                "awarded_at": awarded_at,
            },
        )
        return sticker if created else None

    def _award_first_rating(self, rating: BookClubRating, awarded_at: datetime) -> UserSticker | None:
        """Award "first to rate" if nobody in the club rated this book earlier."""
        rated_earlier = (
            BookClubRating.objects.filter(
                Q(rated_at__lt=rating.rated_at) | Q(rated_at__isnull=True),
                book_club_id=rating.book_club_id,
                book_id=rating.book_id,
                rating__isnull=False,
            )
            .exclude(pk=rating.pk)
            .exists()
        )
        if rated_earlier:
            return None
        return self._award(
            rating,
            slug=FIRST_RATING,
            dedupe_key=f"{FIRST_RATING}:{rating.book_club_id}:{rating.book_id}",
            book=rating.book,
            awarded_at=awarded_at,
        )

    def _award_streaks(self, rating: BookClubRating, awarded_at: datetime) -> list[UserSticker]:
        """Award every streak tier the rating's run of rated club books has reached."""
        run = self.rated_run_length(rating)
        awarded: list[UserSticker] = []
        for tier in STREAK_TIERS:
            if run < tier:
                break
            slug = streak_slug(tier)
            sticker = self._award(
                rating,
                slug=slug,
                dedupe_key=f"{slug}:{rating.book_club_id}:{rating.rated_by_user_id}",
                book=None,
                awarded_at=awarded_at,
            )
            if sticker is not None:
                awarded.append(sticker)
        return awarded

    def rated_run_length(self, rating: BookClubRating) -> int:
        """Count the unbroken run of club books the rater had rated, around this one.

        The club's books are ordered by when they last became the current book. The run
        is anchored on the rated book (not the newest book), so an unrated current book
        doesn't break it, and it extends both ways so rating a book that bridges a gap
        counts the books after it too. Only ratings stamped at or before this rating's
        ``rated_at`` count, and late ratings (``is_historical``) count as unrated.

        Returns:
            The run length, or 0 if the book isn't in the club's history.
        """
        book_order = list(
            BookClubCurrentBookHistory.objects.filter(book_club_id=rating.book_club_id)
            .values("book_id")
            .annotate(last_set_at=models.Max("set_at"))
            .order_by("last_set_at", "book_id")
            .values_list("book_id", flat=True)
        )
        if rating.book_id not in book_order:
            return 0

        rated_book_ids = set(
            BookClubRating.objects.filter(
                Q(rated_at__lte=rating.rated_at) | Q(rated_at__isnull=True),
                book_club_id=rating.book_club_id,
                rated_by_user_id=rating.rated_by_user_id,
                rating__isnull=False,
                is_historical=False,
            ).values_list("book_id", flat=True)
        )
        rated_book_ids.add(rating.book_id)

        index = book_order.index(rating.book_id)
        start = index
        while start > 0 and book_order[start - 1] in rated_book_ids:
            start -= 1
        end = index
        while end < len(book_order) - 1 and book_order[end + 1] in rated_book_ids:
            end += 1
        return end - start + 1

    def backfill(self) -> list[UserSticker]:
        """Replay every rating in ``rated_at`` order through the award rules.

        First copies ``created_at`` into ``rated_at`` for rated rows that have none.
        Awards are pinned to each rating's ``rated_at`` and are not announced (no feed
        entries, no pushes). Safe to run more than once.

        Returns:
            The stickers newly awarded by this run.
        """
        # Ratings from before stickers have no rated_at. created_at is the only data there is;
        # it's approximate for anyone who logged reading progress before rating.
        BookClubRating.objects.filter(rating__isnull=False, rated_at__isnull=True).update(rated_at=F("created_at"))

        ratings = (
            BookClubRating.objects.filter(rating__isnull=False, rated_at__isnull=False)
            .select_related("book_club", "book", "rated_by_user")
            .order_by("rated_at", "pk")
        )
        awarded: list[UserSticker] = []
        for rating in ratings.iterator():
            awarded.extend(self.award_for_rating(rating, awarded_at=rating.rated_at, announce=False))
        return awarded


class UserSticker(models.Model):
    """A sticker a member earned in one of their book clubs (#488)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="stickers",
    )
    sticker = models.CharField(max_length=40, choices=STICKER_CHOICES)
    book_club = models.ForeignKey(
        BookClub,
        on_delete=models.CASCADE,
        related_name="stickers",
    )
    book = models.ForeignKey(
        "Book",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="stickers",
    )
    awarded_at = models.DateTimeField(default=timezone.now)
    dedupe_key = models.CharField(
        max_length=200,
        unique=True,
        help_text="Names the one slot this award fills, so awards are idempotent",
    )

    objects = UserStickerManager()

    class Meta:
        """Meta options."""

        ordering: ClassVar = ["-awarded_at"]

    def __str__(self) -> str:
        """Return string representation."""
        return f"{self.user.username}: {self.definition.name} ({self.book_club.name})"

    @property
    def definition(self) -> StickerDefinition:
        """Return the registry entry for this sticker."""
        return get_sticker(self.sticker)

    def announce(self) -> None:
        """Log the award in the club feed and push it to the member if they want it."""
        name = self.definition.name
        if self.book is not None:
            action.send(
                self.user,
                verb=f"earned the {name} sticker for",
                target=self.book,
                action_object=self.book_club,
            )
        else:
            action.send(
                self.user,
                verb=f"earned the {name} sticker",
                action_object=self.book_club,
            )

        if self.user.notify_sticker_awarded:
            notify_user(
                self.user,
                NotificationType.STICKER_AWARDED,
                {"sticker": self, "book_club": self.book_club, "user": self.user},
            )


class ManagementAction(models.Model):
    """Historical receipt for an actor-scoped direct domain change."""

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    book_club = models.ForeignKey(BookClub, on_delete=models.CASCADE)
    request_key = models.CharField(max_length=512)
    kind = models.CharField(
        max_length=14,
        choices=[
            ("poll", "Poll"),
            ("meeting", "Meeting"),
            ("recommendation", "Recommendation"),
            ("settings", "Club settings"),
        ],
    )
    payload = models.JSONField()
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    objects = ManagementActionManager()

    class Meta:
        """Prevent duplicate actions across retries and adapters."""

        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["user", "book_club", "request_key"], name="management_action_request_unique"
            ),
        ]

    def __str__(self) -> str:
        """Return an audit identifier without private request data."""
        return f"Management action {self.pk}"


class MCPClubGrant(models.Model):
    """Bind one allauth authorization-code family to the club selected at consent."""

    grant_id = models.CharField(primary_key=True, max_length=32, editable=False)
    client = models.ForeignKey("allauth_idp_oidc.Client", on_delete=models.CASCADE, editable=False)
    membership = models.ForeignKey(BookClubMembership, on_delete=models.CASCADE, editable=False)
    # Keep the original club even if an administrator moves the membership row.
    book_club = models.ForeignKey(BookClub, on_delete=models.CASCADE, editable=False)

    def __str__(self) -> str:
        """Describe the client/club selection without exposing credentials."""
        return f"{self.client} — {self.book_club}"


class MCPSpentRefreshToken(models.Model):
    """Recognize previously rotated credentials until their grant is removed."""

    token_hash = models.CharField(primary_key=True, max_length=255, editable=False)
    grant = models.ForeignKey(
        MCPClubGrant, on_delete=models.CASCADE, related_name="spent_refresh_tokens", editable=False
    )

    def __str__(self) -> str:
        """Describe the record without displaying even the credential digest."""
        return f"Spent refresh token for grant {self.grant_id}"


class WrappedViewManager(models.Manager["WrappedView"]):
    """Record who has opened each club's Wrapped (#799)."""

    def record_view(self, book_club: BookClub, user: User, year: int) -> None:
        """Count one opening of a club's Wrapped for this member.

        One UPDATE on every opening after the first, so the recap page stays cheap.
        """
        now = timezone.now()
        updated = self.filter(book_club=book_club, user=user, year=year).update(
            view_count=F("view_count") + 1, last_viewed_at=now
        )
        if not updated:
            self._create_or_bump(book_club, user, year, now=now, view_count=1)

    def record_share(self, book_club: BookClub, user: User, year: int) -> None:
        """Count one tap on a Wrapped Share button for this member."""
        now = timezone.now()
        updated = self.filter(book_club=book_club, user=user, year=year).update(
            share_count=F("share_count") + 1, last_shared_at=now
        )
        if not updated:
            # Sharing means the recap was open, even if that view wasn't recorded.
            self._create_or_bump(book_club, user, year, now=now, view_count=1, share_count=1, last_shared_at=now)

    def _create_or_bump(
        self, book_club: BookClub, user: User, year: int, *, now: datetime, **fields: int | datetime
    ) -> None:
        """Make the member's first record, or bump it if a parallel request made it first."""
        try:
            with transaction.atomic():
                self.create(
                    book_club=book_club, user=user, year=year, first_viewed_at=now, last_viewed_at=now, **fields
                )
        except IntegrityError:
            bump: dict[str, object] = {"last_viewed_at": now}
            if fields.get("share_count"):
                bump |= {"share_count": F("share_count") + 1, "last_shared_at": now}
            else:
                bump["view_count"] = F("view_count") + 1
            self.filter(book_club=book_club, user=user, year=year).update(**bump)


class WrappedView(models.Model):
    """One member's openings of one club's Wrapped for one year (#799)."""

    book_club = models.ForeignKey(BookClub, on_delete=models.CASCADE, related_name="wrapped_views")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="wrapped_views")
    year = models.PositiveSmallIntegerField()
    first_viewed_at = models.DateTimeField(default=timezone.now)
    last_viewed_at = models.DateTimeField(default=timezone.now)
    view_count = models.PositiveIntegerField(default=0)
    share_count = models.PositiveIntegerField(default=0, help_text="Taps on a Share button in the recap")
    last_shared_at = models.DateTimeField(null=True, blank=True)

    objects = WrappedViewManager()

    class Meta:
        """One row per member, club and year."""

        constraints: ClassVar = [
            models.UniqueConstraint(fields=["book_club", "user", "year"], name="wrapped_view_unique"),
        ]

    def __str__(self) -> str:
        """Say who opened which club's Wrapped."""
        return f"{self.user} - {self.book_club} {self.year} Wrapped"


# Import notification models so Django can discover them
from core.notifications.models import ScheduledNotification  # noqa: E402, F401
