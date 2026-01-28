"""Dramatiq tasks for core app.

Re-exports tasks from submodules for django_dramatiq auto-discovery.
"""

from core.notifications.tasks import process_reminders_task

__all__ = ["process_reminders_task"]
