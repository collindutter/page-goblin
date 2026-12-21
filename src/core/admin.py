"""Django admin configuration for core app."""

# ruff: noqa: RUF012
from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import admin, messages
from django.db.models import OuterRef, Subquery

if TYPE_CHECKING:
    from datetime import datetime

    from django.db.models import QuerySet
    from django.http import HttpRequest, HttpResponse
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from webpush.models import PushInformation

from . import models
from .notifications.sender import send_to_user_devices


@admin.register(models.BookClub)
class BookClubAdmin(admin.ModelAdmin):
    """Admin interface for BookClub model."""

    list_display = ["name", "shortcode", "current_book", "created_at"]
    search_fields = ["name", "shortcode"]
    autocomplete_fields = ["current_book"]
    readonly_fields = ["shortcode", "members"]

    fieldsets = [
        (
            None,
            {
                "fields": ["name", "shortcode", "current_book"],
            },
        ),
        (
            "Members (read-only)",
            {
                "fields": ["members"],
                "description": (
                    "To manage memberships and admin privileges, use the BookClubMembership admin interface."
                ),
            },
        ),
    ]


@admin.register(models.User)
class UserAdmin(admin.ModelAdmin):
    """Admin interface for User model."""

    list_display = [
        "username",
        "email",
        "first_name",
        "last_name",
        "date_joined",
        "last_active",
        "last_used_version",
        "whats_new_seen_version",
        "has_push_subscription",
    ]
    search_fields = ["username", "email", "first_name", "last_name"]
    actions = ["send_push_notification"]

    @admin.display(boolean=True, description="Push Subscribed")
    def has_push_subscription(self, obj: models.User) -> bool:
        """Check if user has any push subscriptions."""
        return PushInformation.objects.filter(user=obj).exists()

    @admin.action(description="Send push notification to selected users")
    def send_push_notification(
        self,
        request: HttpRequest,
        queryset: QuerySet[models.User],
    ) -> HttpResponseRedirect | HttpResponse:
        """Send a push notification to selected users."""
        if "apply" in request.POST:
            title = request.POST.get("title", "")
            body = request.POST.get("body", "")
            url = request.POST.get("url", "")

            if not title or not body:
                messages.error(request, "Title and body are required.")
                return HttpResponseRedirect(request.get_full_path())

            payload = {"head": title, "body": body}
            if url:
                payload["url"] = url

            success_count = 0
            skip_count = 0
            for user in queryset:
                # Check if user has push subscriptions
                if not PushInformation.objects.filter(user=user).exists():
                    skip_count += 1
                    continue
                try:
                    send_to_user_devices(user, payload)
                    success_count += 1
                except Exception as e:  # noqa: BLE001
                    messages.warning(request, f"Failed to send to {user.username}: {e}")

            if success_count:
                messages.success(request, f"Sent notification to {success_count} user(s).")
            if skip_count:
                messages.info(request, f"Skipped {skip_count} user(s) with no push subscriptions.")

            return HttpResponseRedirect(reverse("admin:core_user_changelist"))

        return render(
            request,
            "admin/send_notification.html",
            {
                "title": "Send Push Notification",
                "users": queryset,
                "opts": self.model._meta,  # noqa: SLF001
            },
        )


@admin.register(models.BookClubMembership)
class BookClubMembershipAdmin(admin.ModelAdmin):
    """Admin interface for BookClubMembership model."""

    list_display = ["user", "book_club", "role", "status", "created_at"]
    list_filter = ["role__role_type", "status", "book_club"]
    search_fields = ["user__username", "book_club__name"]
    autocomplete_fields = ["user", "book_club"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(models.MembershipStatusHistory)
class MembershipStatusHistoryAdmin(admin.ModelAdmin):
    """Admin interface for MembershipStatusHistory model."""

    list_display = ["membership", "old_status", "new_status", "changed_by", "changed_at"]
    list_filter = ["old_status", "new_status", "changed_at"]
    search_fields = ["membership__user__username", "membership__book_club__name", "reason"]
    autocomplete_fields = ["membership", "changed_by"]
    readonly_fields = ["changed_at"]
    date_hierarchy = "changed_at"


@admin.register(models.BookClubConfiguration)
class BookClubConfigurationAdmin(admin.ModelAdmin):
    """Admin interface for BookClubConfiguration model."""

    list_display = [
        "book_club",
        "voting_permission_type",
        "poll_suggestor_type",
        "rotation_enabled",
        "show_ratings_before_closed",
    ]
    list_filter = ["voting_permission_type", "poll_suggestor_type", "rotation_enabled", "show_ratings_before_closed"]
    search_fields = ["book_club__name"]
    autocomplete_fields = ["book_club"]
    readonly_fields = ["created_at", "updated_at"]

    fieldsets = [
        (
            "Book Club",
            {
                "fields": ["book_club"],
            },
        ),
        (
            "Voting Permissions",
            {
                "fields": ["voting_permission_type", "voting_permission_x", "voting_permission_y"],
            },
        ),
        (
            "Poll Suggesters",
            {
                "fields": ["poll_suggestor_type", "poll_suggestor_x", "allow_suggestion_notes"],
            },
        ),
        (
            "Rating Settings",
            {
                "fields": ["rating_scale_type", "show_ratings_before_closed"],
            },
        ),
        (
            "Rotation Settings",
            {
                "fields": ["rotation_enabled"],
            },
        ),
        (
            "Timestamps",
            {
                "fields": ["created_at", "updated_at"],
            },
        ),
    ]


@admin.register(models.BookClubRotation)
class BookClubRotationAdmin(admin.ModelAdmin):
    """Admin interface for BookClubRotation model."""

    list_display = ["book_club", "rotation_number", "is_active", "started_at", "started_by", "ended_at", "ended_by"]
    list_filter = ["is_active", "book_club", "started_at"]
    search_fields = ["book_club__name"]
    autocomplete_fields = ["book_club", "started_by", "ended_by"]
    readonly_fields = ["started_at", "ended_at"]
    date_hierarchy = "started_at"


@admin.register(models.BookClubRotationMembership)
class BookClubRotationMembershipAdmin(admin.ModelAdmin):
    """Admin interface for BookClubRotationMembership model."""

    list_display = ["get_user", "get_book_club", "rotation", "is_in_rotation", "removed_at", "removed_by"]
    list_filter = ["is_in_rotation", "rotation__book_club", "removed_at"]
    search_fields = ["membership__user__username", "rotation__book_club__name"]
    autocomplete_fields = ["rotation", "membership", "removed_by"]
    readonly_fields = ["created_at", "updated_at", "removed_at"]

    @admin.display(description="User")
    def get_user(self, obj: models.BookClubRotationMembership) -> str:
        """Get the username from the membership."""
        return obj.membership.user.username

    @admin.display(description="Book Club")
    def get_book_club(self, obj: models.BookClubRotationMembership) -> str:
        """Get the book club name from the rotation."""
        return obj.rotation.book_club.name


@admin.register(models.BookClubRotationHistory)
class BookClubRotationHistoryAdmin(admin.ModelAdmin):
    """Admin interface for BookClubRotationHistory model."""

    list_display = ["rotation", "action_type", "get_user", "performed_by", "performed_at"]
    list_filter = ["action_type", "rotation__book_club", "performed_at"]
    search_fields = ["rotation__book_club__name", "membership__user__username", "notes"]
    autocomplete_fields = ["rotation", "membership", "performed_by"]
    readonly_fields = ["performed_at"]
    date_hierarchy = "performed_at"

    @admin.display(description="Member")
    def get_user(self, obj: models.BookClubRotationHistory) -> str:
        """Get the username from the membership if available."""
        return obj.membership.user.username if obj.membership else "N/A"


@admin.register(models.BookClubCurrentBookHistory)
class BookClubCurrentBookHistoryAdmin(admin.ModelAdmin):
    """Admin interface for BookClubCurrentBookHistory model."""

    list_display = ["book_club", "book", "set_by_user", "set_from_poll", "set_at"]
    list_filter = ["book_club", "set_at"]
    search_fields = ["book_club__name", "book__title"]
    date_hierarchy = "set_at"
    readonly_fields = ["set_at"]


@admin.register(models.Book)
class BookAdmin(admin.ModelAdmin):
    """Admin interface for Book model."""

    list_display = ["title", "author", "get_usage_count"]
    search_fields = ["title", "author"]
    list_filter = ["author"]

    @admin.display(description="Times Used")
    def get_usage_count(self, obj: models.Book) -> int:
        """Get the total number of times this book has been used in polls and meetings."""
        return obj.poll_options.count() + obj.meetings.count()


class BookClubPollOptionInline(admin.TabularInline):
    """Inline admin for BookClubPollOption."""

    model = models.BookClubPollOption
    extra = 0
    fields = ["option_index", "book", "added_by_user", "created_at"]
    readonly_fields = ["created_at"]
    autocomplete_fields = ["book", "added_by_user"]


@admin.register(models.BookClubPoll)
class BookClubPollAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPoll model."""

    list_display = ["book_club", "voting_type", "poll_opens_at", "poll_closes_at", "owned_by_user"]
    list_filter = ["voting_type", "book_club"]
    search_fields = ["book_club__name"]
    autocomplete_fields = ["book_club", "owned_by_user"]
    filter_horizontal = ["selected_suggestors"]
    readonly_fields = ["created_at", "updated_at"]
    date_hierarchy = "poll_closes_at"
    inlines = [BookClubPollOptionInline]


@admin.register(models.BookClubPollOption)
class BookClubPollOptionAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPollOption model."""

    list_display = ["poll", "book", "option_index", "added_by_user", "created_at"]
    list_filter = ["poll__book_club", "created_at"]
    search_fields = ["book__title", "book__author", "poll__book_club__name"]
    autocomplete_fields = ["poll", "book", "added_by_user"]
    readonly_fields = ["created_at"]


class BookClubPollVoteOptionInline(admin.TabularInline):
    """Inline admin for BookClubPollVoteOption."""

    model = models.BookClubPollVoteOption
    extra = 0
    fields = ["option", "rank"]
    autocomplete_fields = ["option"]


@admin.register(models.BookClubPollVote)
class BookClubPollVoteAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPollVote model."""

    list_display = ["poll", "user", "created_at"]
    list_filter = ["poll__book_club", "created_at"]
    search_fields = ["user__username", "poll__book_club__name"]
    autocomplete_fields = ["poll", "user", "promise"]
    readonly_fields = ["created_at"]
    inlines = [BookClubPollVoteOptionInline]


@admin.register(models.BookClubPollVoteOption)
class BookClubPollVoteOptionAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPollVoteOption model."""

    list_display = ["vote", "option", "rank", "get_voter", "get_book"]
    list_filter = ["rank"]
    autocomplete_fields = ["vote", "option"]

    @admin.display(description="Voter")
    def get_voter(self, obj: models.BookClubPollVoteOption) -> str:
        """Get the voter's username."""
        return obj.vote.user.username

    @admin.display(description="Book")
    def get_book(self, obj: models.BookClubPollVoteOption) -> str:
        """Get the book title."""
        return obj.option.book.title


class MeetingPlaceRatingInline(admin.TabularInline):
    """Members' ratings of where a meeting was held, shown on the meeting."""

    model = models.MeetingPlaceRating
    extra = 0
    fields = ["user", "rating", "created_at"]
    readonly_fields = ["created_at"]
    autocomplete_fields = ["user"]


@admin.register(models.Meeting)
class MeetingAdmin(admin.ModelAdmin):
    """Admin interface for Meeting model."""

    list_display = ["book_club", "book", "meeting_at", "meeting_location", "in_charge_user"]
    list_filter = ["book_club", "meeting_at"]
    search_fields = ["book_club__name", "book__title", "meeting_location"]
    autocomplete_fields = ["book_club", "in_charge_user", "book", "proposal"]
    date_hierarchy = "meeting_at"
    inlines = [MeetingPlaceRatingInline]


@admin.register(models.MeetingPlaceRating)
class MeetingPlaceRatingAdmin(admin.ModelAdmin):
    """Admin interface for MeetingPlaceRating model."""

    list_display = ["get_location", "meeting", "user", "rating", "created_at"]
    list_filter = ["rating", "meeting__book_club"]
    search_fields = ["meeting__meeting_location", "meeting__book__title", "user__username"]
    autocomplete_fields = ["meeting", "user"]
    readonly_fields = ["created_at", "updated_at"]
    list_select_related = ["meeting", "meeting__book", "user"]

    @admin.display(description="Place", ordering="meeting__meeting_location")
    def get_location(self, obj: models.MeetingPlaceRating) -> str:
        """Get the meeting's location."""
        return obj.meeting.meeting_location


@admin.register(models.MeetingProposal)
class MeetingProposalAdmin(admin.ModelAdmin):
    """Admin interface for MeetingProposal model."""

    list_display = ["title", "book_club", "status", "closes_at", "created_by", "created_at"]
    list_filter = ["status", "book_club", "closes_at"]
    search_fields = ["title", "description", "book_club__name"]
    autocomplete_fields = ["book_club", "created_by"]
    readonly_fields = ["created_at", "updated_at"]
    date_hierarchy = "closes_at"


@admin.register(models.MeetingAvailability)
class MeetingAvailabilityAdmin(admin.ModelAdmin):
    """Admin interface for MeetingAvailability model."""

    list_display = ["proposal", "user", "datetime", "availability_level"]
    list_filter = ["proposal", "availability_level", "datetime"]
    search_fields = ["proposal__title", "user__username"]
    autocomplete_fields = ["proposal", "user"]
    date_hierarchy = "datetime"


@admin.register(models.BookClubRating)
class BookClubRatingAdmin(admin.ModelAdmin):
    """Admin interface for BookClubRating model."""

    list_display = ["book_club", "book", "rated_by_user", "rating", "is_historical", "created_at"]
    list_filter = ["book_club", "rating", "is_historical", "created_at"]
    search_fields = ["rated_by_user__username", "book__title", "book_club__name"]
    autocomplete_fields = ["book_club", "book", "rated_by_user"]
    readonly_fields = ["created_at"]


@admin.register(models.WrappedView)
class WrappedViewAdmin(admin.ModelAdmin):
    """Who has opened each club's Wrapped (#799). Read only: the recap page writes these."""

    list_display = ["user", "book_club", "year", "view_count", "first_viewed_at", "last_viewed_at", "share_count"]
    list_filter = ["year", "book_club"]
    search_fields = ["user__username", "book_club__name"]
    list_select_related = ["user", "book_club"]
    readonly_fields = [
        "book_club",
        "user",
        "year",
        "first_viewed_at",
        "last_viewed_at",
        "view_count",
        "share_count",
        "last_shared_at",
    ]
    ordering = ["-last_viewed_at"]

    def has_add_permission(self, request: HttpRequest) -> bool:  # noqa: ARG002
        """Views are recorded by the recap page, not added by hand."""
        return False


@admin.register(models.UserSticker)
class UserStickerAdmin(admin.ModelAdmin):
    """Stickers members have earned. The award rules add them; remove a wrong one here."""

    list_display = ["user", "sticker", "book_club", "book", "awarded_at"]
    list_filter = ["sticker", "book_club", "awarded_at"]
    search_fields = ["user__username", "book_club__name", "book__title"]
    list_select_related = ["user", "book_club", "book"]
    autocomplete_fields = ["user", "book_club", "book"]
    readonly_fields = ["dedupe_key"]
    date_hierarchy = "awarded_at"
    ordering = ["-awarded_at"]


@admin.register(models.CurrentBookPromise)
class CurrentBookPromiseAdmin(admin.ModelAdmin):
    """Admin interface for CurrentBookPromise model."""

    list_display = ["user", "book", "book_club", "created_at", "get_rated_at", "get_late"]
    list_filter = ["book_club", "created_at"]
    search_fields = ["user__username", "book__title", "book_club__name"]
    autocomplete_fields = ["book_club", "book", "user"]
    readonly_fields = ["created_at"]
    date_hierarchy = "created_at"

    def get_queryset(self, request: HttpRequest) -> QuerySet[models.CurrentBookPromise]:
        """Annotate each promise with when the member rated the book, and whether that rating was late.

        A progress-only row with no rating value doesn't count. Ratings from before ``rated_at`` existed
        fall back to ``created_at``.
        """
        rating = models.BookClubRating.objects.filter(
            book_club=OuterRef("book_club"),
            book=OuterRef("book"),
            rated_by_user=OuterRef("user"),
            rating__isnull=False,
        )
        return (
            super()
            .get_queryset(request)
            .select_related("user", "book", "book_club")
            .annotate(
                rated_at=Subquery(rating.values("rated_at")[:1]),
                rating_created_at=Subquery(rating.values("created_at")[:1]),
                rated_late=Subquery(rating.values("is_historical")[:1]),
            )
        )

    @admin.display(description="Rated", ordering="rated_at")
    def get_rated_at(self, obj: models.CurrentBookPromise) -> datetime | None:
        """When the member rated the book they promised to finish, if they have."""
        return getattr(obj, "rated_at", None) or getattr(obj, "rating_created_at", None)

    @admin.display(description="Rated after the club finished the book", boolean=True, ordering="rated_late")
    def get_late(self, obj: models.CurrentBookPromise) -> bool | None:
        """Whether the rating came after the club's rating window closed; empty when not rated yet."""
        if self.get_rated_at(obj) is None:
            return None
        return bool(getattr(obj, "rated_late", False))


@admin.register(models.UserFeedback)
class UserFeedbackAdmin(admin.ModelAdmin):
    """Admin interface for UserFeedback model."""

    list_display = ["feedback_type", "user", "created_at", "email_sent"]
    list_filter = ["feedback_type", "email_sent", "created_at"]
    search_fields = ["user__username", "description"]
    readonly_fields = ["created_at", "updated_at", "email_sent_at"]
    date_hierarchy = "created_at"
