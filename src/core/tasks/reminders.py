"""Dramatiq tasks for reminder notifications."""

from __future__ import annotations

import logging
from io import StringIO

import dramatiq
from django.core.management import call_command

logger = logging.getLogger(__name__)


@dramatiq.actor(max_retries=3, min_backoff=1000, max_backoff=60000)
def process_reminders_task() -> None:
    """Process reminder notifications via Dramatiq.

    This task runs the process_reminders management command to send
    reminder notifications for:
    - Poll suggestion windows closing soon (to non-suggesters)
    - Polls closing within 2 hours (to non-voters)
    - Meeting proposals closing within 2 hours (to non-responders)
    - Meetings occurring within 1 day (to all members)
    """
    logger.info("Starting process_reminders_task")

    # Capture output from the management command
    out = StringIO()
    call_command("process_reminders", stdout=out)

    output = out.getvalue()
    logger.info("process_reminders output: %s", output)
