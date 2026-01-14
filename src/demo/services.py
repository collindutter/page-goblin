"""Demo session services.

This module handles creation and cleanup of ephemeral demo sessions.
Full implementation will be added in Step 3.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.utils import timezone

from core.models import User

# Demo session duration
DEMO_SESSION_HOURS = 12


def create_demo_session() -> User:
    """Create an ephemeral demo user with pre-seeded data.

    Creates a unique demo user with a random username suffix,
    sets expiry time, and clones template demo data.

    Returns:
        The created demo User instance.
    """
    # Generate unique username
    unique_id = str(uuid.uuid4())[:8]
    username = f"demo_{unique_id}"

    # Create demo user
    demo_user = User.objects.create_user(
        username=username,
        email=f"{username}@demo.invalid",
        password=None,  # No password needed, can't log in normally
        is_demo=True,
        demo_expires_at=timezone.now() + timedelta(hours=DEMO_SESSION_HOURS),
    )

    # Clone template data (full implementation in Step 3)
    clone_template_data(demo_user)

    return demo_user


def clone_template_data(demo_user: User) -> None:
    """Clone pre-seeded demo data to a demo user.

    Creates book clubs, members, polls, meetings, ratings, etc.
    Full implementation will be added in Step 3.

    Args:
        demo_user: The demo user to create data for.
    """
    # Placeholder - full implementation in Step 3


def cleanup_expired_demo_sessions() -> int:
    """Delete all expired demo users and their data.

    Returns:
        Number of demo sessions cleaned up.
    """
    expired_users = User.objects.filter(
        is_demo=True,
        demo_expires_at__lt=timezone.now(),
    )

    count = expired_users.count()

    for user in expired_users:
        # Activity stream cleanup will be added in Step 8
        user.delete()  # Cascade handles related data

    return count
