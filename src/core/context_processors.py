"""Context processors for making settings available in templates."""

from django.conf import settings
from django.http import HttpRequest


def theme_settings(_request: HttpRequest) -> dict[str, str]:
    """Make theme settings available in all templates."""
    return {
        "THEME_DEFAULT": settings.THEME_DEFAULT,
        "THEME_DARK": settings.THEME_DARK,
    }
