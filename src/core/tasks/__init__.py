"""Dramatiq tasks for core app."""

from core.tasks.proposals import process_proposals_task
from core.tasks.reminders import process_reminders_task

__all__ = ["process_proposals_task", "process_reminders_task"]
