"""Django app configuration for core app."""

from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Configuration for the core app."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self) -> None:
        """Import signal handlers when app is ready."""
        # Register models with django-activity-stream
        from actstream import registry  # noqa: PLC0415

        import core.signals  # noqa: F401, PLC0415
        from core.models import (  # noqa: PLC0415
            Book,
            BookClub,
            BookClubPoll,
            BookClubRotation,
            BookRecommendation,
            User,
        )

        registry.register(User)
        registry.register(Book)
        registry.register(BookClub)
        registry.register(BookClubPoll)
        registry.register(BookClubRotation)
        registry.register(BookRecommendation)

        # Initialize PostHog analytics
        self._initialize_posthog()

    def _initialize_posthog(self) -> None:
        """Initialize PostHog SDK with settings from Django settings."""
        import posthog  # noqa: PLC0415
        from django.conf import settings  # noqa: PLC0415

        if settings.POSTHOG_DISABLED:
            # Set a dummy API key so the SDK doesn't crash on initialization,
            # but mark as disabled so it won't actually send any data
            posthog.api_key = "disabled"
            posthog.disabled = True
        else:
            posthog.api_key = settings.POSTHOG_API_KEY
            posthog.host = settings.POSTHOG_HOST

        if settings.DEBUG:
            posthog.debug = True
