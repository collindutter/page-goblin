"""API app configuration."""

from django.apps import AppConfig


class ApiConfig(AppConfig):
    """API app for mobile client."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "api"
