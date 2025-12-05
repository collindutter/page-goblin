"""Django admin configuration for core app."""

# ruff: noqa: RUF012
from __future__ import annotations

from django.contrib import admin

from . import models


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

    list_display = ["username", "email", "first_name", "last_name", "date_joined"]
    search_fields = ["username", "email", "first_name", "last_name"]


@admin.register(models.BookClubMembership)
class BookClubMembershipAdmin(admin.ModelAdmin):
    """Admin interface for BookClubMembership model."""

    list_display = ["user", "book_club", "is_admin", "status", "created_at"]
    list_filter = ["is_admin", "status", "book_club"]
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

    list_display = ["book_club", "voting_permission_type", "poll_suggestor_type", "rotation_enabled"]
    list_filter = ["voting_permission_type", "poll_suggestor_type", "rotation_enabled"]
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
            "Poll Suggestors",
            {
                "fields": ["poll_suggestor_type", "poll_suggestor_x"],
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
    autocomplete_fields = ["poll", "user"]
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


class BookClubRatingInline(admin.TabularInline):
    """Inline admin for BookClubRating."""

    model = models.BookClubRating
    extra = 0
    fields = ["rated_by_user", "rating", "created_at"]
    readonly_fields = ["created_at"]
    autocomplete_fields = ["rated_by_user"]


@admin.register(models.Meeting)
class MeetingAdmin(admin.ModelAdmin):
    """Admin interface for Meeting model."""

    list_display = ["book_club", "book", "meeting_at", "meeting_location", "in_charge_user"]
    list_filter = ["book_club", "meeting_at"]
    search_fields = ["book_club__name", "book__title", "meeting_location"]
    autocomplete_fields = ["book_club", "in_charge_user", "book", "proposal"]
    date_hierarchy = "meeting_at"
    inlines = [BookClubRatingInline]


@admin.register(models.MeetingProposal)
class MeetingProposalAdmin(admin.ModelAdmin):
    """Admin interface for MeetingProposal model."""

    list_display = ["title", "book_club", "status", "date_start", "date_end", "created_by", "created_at"]
    list_filter = ["status", "book_club", "date_start"]
    search_fields = ["title", "description", "book_club__name"]
    autocomplete_fields = ["book_club", "created_by"]
    readonly_fields = ["created_at", "updated_at"]
    date_hierarchy = "date_start"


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

    list_display = ["book_club", "book", "rated_by_user", "rating", "get_meeting", "created_at"]
    list_filter = ["book_club", "rating", "created_at"]
    search_fields = ["rated_by_user__username", "book__title", "book_club__name"]
    autocomplete_fields = ["book_club", "book", "meeting", "rated_by_user"]
    readonly_fields = ["created_at"]

    @admin.display(description="Meeting")
    def get_meeting(self, obj: models.BookClubRating) -> str:
        """Display meeting info if associated."""
        if obj.meeting:
            return f"{obj.meeting.book.title} - {obj.meeting.meeting_at.strftime('%Y-%m-%d')}"
        return "No meeting"
