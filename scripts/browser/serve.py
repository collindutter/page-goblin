"""Serve an isolated application for browser tests, without external side effects."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.conf import settings
from django.core.management import call_command


def main() -> None:
    """Discard the browser-test database when the server exits."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    with TemporaryDirectory(prefix="page-goblin-ui-") as directory:
        os.environ.update(
            DJANGO_SETTINGS_MODULE="page_goblin.settings",
            DATABASE_URL=f"sqlite:///{directory}/db.sqlite3",
            DEBUG="True",
            USE_HTTPS_COOKIES="False",
            ALLOWED_HOSTS="127.0.0.1,localhost",
            SENTRY_DSN="",
            POSTHOG_DISABLED="True",
            DJANGO_LOG_LEVEL="WARNING",
            R2_ACCOUNT_ID="",
            R2_ACCESS_KEY_ID="",
            R2_SECRET_ACCESS_KEY="",
            R2_BUCKET_NAME="",
            GOOGLE_OAUTH_CLIENT_ID="",
            GOOGLE_OAUTH_SECRET="",
        )
        settings.INTERNAL_IPS = []
        settings.MIDDLEWARE = [
            middleware for middleware in settings.MIDDLEWARE if not middleware.startswith("django_browser_reload.")
        ]
        settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
        settings.ACCOUNT_RATE_LIMITS = {}
        settings.DRAMATIQ_BROKER = {
            "BROKER": "dramatiq.brokers.stub.StubBroker",
            "OPTIONS": {},
            "MIDDLEWARE": [],
        }
        settings.DEMO_REDIS_URL = "redis://127.0.0.1:9/0"
        django.setup()
        call_command("migrate", interactive=False, verbosity=0)
        call_command("runserver", "127.0.0.1:8001", use_reloader=False)


if __name__ == "__main__":
    main()
