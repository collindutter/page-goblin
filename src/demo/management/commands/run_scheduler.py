"""Management command to run the APScheduler for periodic tasks."""

from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.conf import settings
from django.core.management.base import BaseCommand
from django_apscheduler.jobstores import DjangoJobStore
from django_apscheduler.models import DjangoJobExecution

logger = logging.getLogger(__name__)

# Schedule intervals
CLEANUP_INTERVAL_MINUTES = 30
OLD_EXECUTIONS_MAX_AGE_SECONDS = 604_800  # 7 days


def delete_old_job_executions(max_age: int = OLD_EXECUTIONS_MAX_AGE_SECONDS) -> None:
    """Delete job execution records older than max_age seconds.

    Args:
        max_age: Maximum age in seconds (default 7 days).
    """
    DjangoJobExecution.objects.delete_old_job_executions(max_age)


class Command(BaseCommand):
    """Run the APScheduler for periodic task scheduling."""

    help = "Runs APScheduler to schedule periodic Dramatiq tasks"

    def handle(self, *_args: object, **_options: object) -> None:
        """Execute the scheduler."""
        from demo.tasks import cleanup_expired_demo_sessions_task  # noqa: PLC0415

        scheduler = BlockingScheduler(timezone=settings.TIME_ZONE)
        scheduler.add_jobstore(DjangoJobStore(), "default")

        # Schedule demo cleanup every 30 minutes
        scheduler.add_job(
            cleanup_expired_demo_sessions_task.send,
            trigger=IntervalTrigger(minutes=CLEANUP_INTERVAL_MINUTES),
            id="cleanup_demo_sessions",
            name="Clean up expired demo sessions",
            replace_existing=True,
        )

        # Schedule cleanup of old job execution records (weekly)
        scheduler.add_job(
            delete_old_job_executions,
            trigger=IntervalTrigger(days=7),
            id="delete_old_job_executions",
            name="Delete old APScheduler job executions",
            replace_existing=True,
        )

        self.stdout.write(self.style.SUCCESS("Starting APScheduler..."))
        self.stdout.write(f"Demo cleanup scheduled every {CLEANUP_INTERVAL_MINUTES} minutes")
        self.stdout.write("Press Ctrl+C to exit")

        try:
            scheduler.start()
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("Shutting down scheduler..."))
            scheduler.shutdown()
            self.stdout.write(self.style.SUCCESS("Scheduler shut down successfully"))
