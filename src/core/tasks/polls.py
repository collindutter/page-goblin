"""Dramatiq tasks for poll status transitions."""

from __future__ import annotations

import logging
from io import StringIO

import dramatiq
from django.core.management import call_command

logger = logging.getLogger(__name__)


@dramatiq.actor(max_retries=3, min_backoff=1000, max_backoff=60000)
def process_polls_task() -> None:
    """Process poll status transitions via Dramatiq.

    This task runs the process_polls management command to handle:
    - DRAFT → ACTIVE transitions (sends POLL_OPEN_FOR_VOTING notification)
    - DRAFT → CANCELLED transitions (for polls with no options)
    - ACTIVE → CLOSED transitions (sends POLL_RESULTS_AVAILABLE notification)
    """
    logger.info("Starting process_polls_task")

    # Capture output from the management command
    out = StringIO()
    call_command("process_polls", stdout=out)

    output = out.getvalue()
    logger.info("process_polls output: %s", output)
