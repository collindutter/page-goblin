"""Management command to run the APScheduler for periodic tasks."""

from __future__ import annotations

import logging

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED
from apscheduler.executors.pool import ThreadPoolExecutor as APSchedulerThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone
from django_apscheduler.jobstores import DjangoJobStore
from django_apscheduler.models import DjangoJobExecution

logger = logging.getLogger(__name__)

# Schedule intervals
CLEANUP_INTERVAL_MINUTES = 30
REMINDER_INTERVAL_MINUTES = 1
POLLS_INTERVAL_MINUTES = 1
PROPOSALS_INTERVAL_MINUTES = 1
OLD_EXECUTIONS_MAX_AGE_SECONDS = 604_800  # 7 days


def job_listener(event: object) -> None:
    """Log job execution events.

    Args:
        event: The APScheduler event object.
    """
    from apscheduler.events import JobExecutionEvent  # noqa: PLC0415

    if not isinstance(event, JobExecutionEvent):
        return

    if event.exception:
        logger.error(
            "[%s] Job %s FAILED with exception: %s",
            timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
            event.job_id,
            event.exception,
        )
    else:
        logger.info(
            "[%s] Job %s executed successfully",
            timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
            event.job_id,
        )


def trigger_cleanup_task() -> None:
    """Wrapper function to trigger the cleanup task.

    This wrapper exists because APScheduler needs to pickle job functions,
    and dramatiq's .send() method cannot be pickled directly.
    """
    from demo.tasks import cleanup_expired_demo_sessions_task  # noqa: PLC0415

    logger.info("Scheduler triggering cleanup_expired_demo_sessions_task")
    cleanup_expired_demo_sessions_task.send()


def trigger_reminders_task() -> None:
    """Wrapper function to trigger the reminder notifications task.

    This wrapper exists because APScheduler needs to pickle job functions,
    and dramatiq's .send() method cannot be pickled directly.
    """
    from core.tasks.reminders import process_reminders_task  # noqa: PLC0415

    logger.info("Scheduler triggering process_reminders_task")
    process_reminders_task.send()


def trigger_polls_task() -> None:
    """Wrapper function to trigger the poll status transitions task.

    This wrapper exists because APScheduler needs to pickle job functions,
    and dramatiq's .send() method cannot be pickled directly.
    """
    from core.tasks.polls import process_polls_task  # noqa: PLC0415

    logger.info("Scheduler triggering process_polls_task")
    process_polls_task.send()


def trigger_proposals_task() -> None:
    """Wrapper function to trigger the meeting proposal status transitions task.

    This wrapper exists because APScheduler needs to pickle job functions,
    and dramatiq's .send() method cannot be pickled directly.
    """
    from core.tasks.proposals import process_proposals_task  # noqa: PLC0415

    logger.info("Scheduler triggering process_proposals_task")
    process_proposals_task.send()


def delete_old_job_executions(max_age: int = OLD_EXECUTIONS_MAX_AGE_SECONDS) -> None:
    """Delete job execution records older than max_age seconds.

    Args:
        max_age: Maximum age in seconds (default 7 days).
    """
    logger.info("Deleting old job executions older than %d seconds", max_age)
    DjangoJobExecution.objects.delete_old_job_executions(max_age)
    logger.info("Old job execution cleanup complete")


def delete_old_dramatiq_tasks(max_age: int = OLD_EXECUTIONS_MAX_AGE_SECONDS) -> None:
    """Delete Dramatiq task records older than max_age seconds.

    Args:
        max_age: Maximum age in seconds (default 7 days).
    """
    from django_dramatiq.models import Task  # noqa: PLC0415

    logger.info("Deleting old Dramatiq tasks older than %d seconds", max_age)
    Task.tasks.delete_old_tasks(max_age)
    logger.info("Old Dramatiq task cleanup complete")


class Command(BaseCommand):
    """Run the APScheduler for periodic task scheduling."""

    help = "Runs APScheduler to schedule periodic Dramatiq tasks"

    def create_scheduler(self) -> BlockingScheduler:
        """Configure the existing scheduler; restart scans current deadlines, not missed ticks."""
        # Limit to 3 worker threads to avoid exhausting the DB connection pool (max_size=10).
        # APScheduler's default of 10 threads would each hold a Django connection open indefinitely.
        scheduler = BlockingScheduler(
            executors={"default": APSchedulerThreadPoolExecutor(max_workers=3)},
            timezone=settings.TIME_ZONE,
        )
        scheduler.add_jobstore(DjangoJobStore(), "default")

        # Add event listeners for logging
        scheduler.add_listener(job_listener, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR)

        # Schedule demo cleanup every 30 minutes
        scheduler.add_job(
            trigger_cleanup_task,
            trigger=IntervalTrigger(minutes=CLEANUP_INTERVAL_MINUTES),
            id="cleanup_demo_sessions",
            name="Clean up expired demo sessions",
            replace_existing=True,
        )

        # Scan persisted deadlines immediately after restart, then every minute.
        # Missed ticks need one current-state scan, not a replay of each old interval.
        catch_up_at = timezone.now()
        # Schedule reminder notifications every minute
        scheduler.add_job(
            trigger_reminders_task,
            trigger=IntervalTrigger(minutes=REMINDER_INTERVAL_MINUTES),
            id="process_reminders",
            name="Process reminder notifications",
            replace_existing=True,
            next_run_time=catch_up_at,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=None,
        )

        # Schedule poll status transitions every minute
        scheduler.add_job(
            trigger_polls_task,
            trigger=IntervalTrigger(minutes=POLLS_INTERVAL_MINUTES),
            id="process_polls",
            name="Process poll status transitions",
            replace_existing=True,
            next_run_time=catch_up_at,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=None,
        )

        # Schedule proposal status transitions every minute
        scheduler.add_job(
            trigger_proposals_task,
            trigger=IntervalTrigger(minutes=PROPOSALS_INTERVAL_MINUTES),
            id="process_proposals",
            name="Process proposal status transitions",
            replace_existing=True,
            next_run_time=catch_up_at,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=None,
        )

        # Schedule cleanup of old job execution records (weekly)
        scheduler.add_job(
            delete_old_job_executions,
            trigger=IntervalTrigger(days=7),
            id="delete_old_job_executions",
            name="Delete old APScheduler job executions",
            replace_existing=True,
        )

        # Schedule cleanup of old Dramatiq task records (weekly)
        scheduler.add_job(
            delete_old_dramatiq_tasks,
            trigger=IntervalTrigger(days=7),
            id="delete_old_dramatiq_tasks",
            name="Delete old Dramatiq task records",
            replace_existing=True,
        )

        return scheduler

    def handle(self, *_args: object, **_options: object) -> None:
        """Execute the scheduler."""
        scheduler = self.create_scheduler()
        self.stdout.write("=" * 60)
        self.stdout.write(self.style.SUCCESS("Starting APScheduler..."))
        self.stdout.write(f"Timezone: {settings.TIME_ZONE}")
        self.stdout.write(f"Current time: {timezone.now()}")
        self.stdout.write("")
        self.stdout.write("Scheduled jobs:")
        self.stdout.write(f"  - cleanup_demo_sessions: every {CLEANUP_INTERVAL_MINUTES} minute(s)")
        self.stdout.write(f"  - process_reminders: every {REMINDER_INTERVAL_MINUTES} minute(s)")
        self.stdout.write(f"  - process_polls: every {POLLS_INTERVAL_MINUTES} minute(s)")
        self.stdout.write(f"  - process_proposals: every {PROPOSALS_INTERVAL_MINUTES} minute(s)")
        self.stdout.write("  - delete_old_job_executions: every 7 days")
        self.stdout.write("  - delete_old_dramatiq_tasks: every 7 days")
        self.stdout.write("")
        self.stdout.write("=" * 60)
        self.stdout.write("Scheduler running. Press Ctrl+C to exit.")

        try:
            scheduler.start()
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING("Shutting down scheduler..."))
            scheduler.shutdown()
            self.stdout.write(self.style.SUCCESS("Scheduler shut down successfully"))
