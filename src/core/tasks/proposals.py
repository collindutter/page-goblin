"""Dramatiq tasks for meeting proposal status transitions."""

from __future__ import annotations

import logging
from io import StringIO

import dramatiq
from django.core.management import call_command

logger = logging.getLogger(__name__)


@dramatiq.actor(max_retries=3, min_backoff=1000, max_backoff=60000)
def process_proposals_task() -> None:
    """Process meeting proposal status transitions via Dramatiq.

    This task runs the process_proposals management command to handle:
    - OPEN → CLOSED transitions (sends MEETING_PROPOSAL_CLOSED notification)
    """
    logger.info("Starting process_proposals_task")

    # Capture output from the management command
    out = StringIO()
    call_command("process_proposals", stdout=out)

    output = out.getvalue()
    logger.info("process_proposals output: %s", output)
