"""Context processors for making settings available in templates."""

from typing import TYPE_CHECKING, Any, cast

from django.conf import settings

from core.models import BookClubMembership, User

if TYPE_CHECKING:
    from django.http import HttpRequest


def theme_settings(_request: HttpRequest) -> dict[str, str]:
    """Make theme settings available in all templates."""
    return {
        "THEME_DEFAULT": settings.THEME_DEFAULT,
        "THEME_DARK": settings.THEME_DARK,
    }


def user_memberships(request: HttpRequest) -> dict[str, Any]:
    """Provide ordered book club memberships for authenticated users."""
    if not request.user.is_authenticated:
        return {}

    return {
        "ordered_memberships": BookClubMembership.objects.filter(user=request.user)
        .select_related("book_club")
        .ordered_for_display(),
    }


def app_version(_request: HttpRequest) -> dict[str, str]:
    """Make application version available in all templates."""
    return {
        "APP_VERSION": settings.APP_VERSION,
    }


def whats_new(request: HttpRequest) -> dict[str, Any]:
    """Count release notes the signed-in user hasn't caught up on, for the menu dot."""
    if not request.user.is_authenticated:
        return {}
    unseen = cast("User", request.user).unseen_releases()
    return {"whats_new_unseen_count": sum(release.note_count for release in unseen)}


def posthog_settings(request: HttpRequest) -> dict[str, Any]:
    """Make PostHog settings available in all templates."""
    return {
        "POSTHOG_API_KEY": settings.POSTHOG_API_KEY,
        "POSTHOG_HOST": settings.POSTHOG_HOST,
        "POSTHOG_DISABLED": settings.POSTHOG_DISABLED or not settings.POSTHOG_MW_REQUEST_FILTER(request),
    }
