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
        from core.models import Book, BookClub, BookClubPoll, BookClubRotation, User  # noqa: PLC0415

        registry.register(User)
        registry.register(Book)
        registry.register(BookClub)
        registry.register(BookClubPoll)
        registry.register(BookClubRotation)
