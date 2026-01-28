"""Dramatiq tasks for core app."""

from core.tasks.reminders import process_reminders_task

__all__ = ["process_reminders_task"]
