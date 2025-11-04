"""Django admin configuration for core app."""

# ruff: noqa: RUF012
from django.contrib import admin

from . import models


class BookClubMembershipInline(admin.TabularInline):
    """Inline admin for book club memberships."""

    model = models.BookClubMembership
    extra = 1


@admin.register(models.BookClub)
class BookClubAdmin(admin.ModelAdmin):
    """Admin interface for BookClub model."""

    list_display = ["name", "created_at"]
    search_fields = ["name"]
    inlines = [BookClubMembershipInline]


@admin.register(models.User)
class UserAdmin(admin.ModelAdmin):
    """Admin interface for User model."""

    list_display = ["username", "email", "first_name", "last_name", "date_joined"]
    search_fields = ["username", "email", "first_name", "last_name"]


@admin.register(models.BookClubMembership)
class BookClubMembershipAdmin(admin.ModelAdmin):
    """Admin interface for BookClubMembership model."""

    list_display = ["user", "book_club", "is_admin", "created_at"]
    list_filter = ["is_admin", "book_club"]
    search_fields = ["user__username", "book_club__name"]


@admin.register(models.BookClubConfiguration)
class BookClubConfigurationAdmin(admin.ModelAdmin):
    """Admin interface for BookClubConfiguration model."""

    list_display = ["book_club", "meeting_frequency_days"]


@admin.register(models.Book)
class BookAdmin(admin.ModelAdmin):
    """Admin interface for Book model."""

    list_display = ["title", "author"]
    search_fields = ["title", "author"]


@admin.register(models.BookClubPoll)
class BookClubPollAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPoll model."""

    list_display = ["book_club", "voting_type", "poll_closes_at", "owned_by_user"]
    list_filter = ["voting_type", "book_club"]
    date_hierarchy = "poll_closes_at"


@admin.register(models.BookClubPollOption)
class BookClubPollOptionAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPollOption model."""

    list_display = ["poll", "book", "option_index"]
    list_filter = ["poll"]


@admin.register(models.BookClubPollVote)
class BookClubPollVoteAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPollVote model."""

    list_display = ["poll", "user", "created_at"]
    list_filter = ["poll"]


@admin.register(models.BookClubPollVoteOption)
class BookClubPollVoteOptionAdmin(admin.ModelAdmin):
    """Admin interface for BookClubPollVoteOption model."""

    list_display = ["vote", "option", "rank"]


@admin.register(models.Meeting)
class MeetingAdmin(admin.ModelAdmin):
    """Admin interface for Meeting model."""

    list_display = ["book_club", "book", "meeting_at", "meeting_location", "in_charge_user"]
    list_filter = ["book_club"]
    date_hierarchy = "meeting_at"


@admin.register(models.MeetingProposal)
class MeetingProposalAdmin(admin.ModelAdmin):
    """Admin interface for MeetingProposal model."""

    list_display = ["title", "book_club", "status", "date_start", "date_end", "created_by", "created_at"]
    list_filter = ["status", "book_club"]
    search_fields = ["title", "description"]
    date_hierarchy = "date_start"


@admin.register(models.MeetingAvailability)
class MeetingAvailabilityAdmin(admin.ModelAdmin):
    """Admin interface for MeetingAvailability model."""

    list_display = ["proposal", "user", "datetime", "availability_level"]
    list_filter = ["proposal", "availability_level"]
    date_hierarchy = "datetime"


@admin.register(models.BookClubRating)
class BookClubRatingAdmin(admin.ModelAdmin):
    """Admin interface for BookClubRating model."""

    list_display = ["meeting", "rated_by_user", "rating", "created_at"]
    list_filter = ["meeting"]
