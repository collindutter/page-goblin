"""Shared fixtures for demo app tests."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

User = get_user_model()


@pytest.fixture
def expired_demo_user(db):
    """Create an expired demo user."""
    return User.objects.create_user(
        username="demo_expired",
        email="demo_expired@demo.invalid",
        password=None,
        is_demo=True,
        demo_expires_at=timezone.now() - timedelta(hours=1),
    )


@pytest.fixture
def active_demo_user(db):
    """Create an active (non-expired) demo user."""
    return User.objects.create_user(
        username="demo_active",
        email="demo_active@demo.invalid",
        password=None,
        is_demo=True,
        demo_expires_at=timezone.now() + timedelta(hours=12),
    )


@pytest.fixture
def regular_user(db):
    """Create a regular (non-demo) user."""
    return User.objects.create_user(
        username="regular_user",
        email="regular@example.com",
        password="testpass123",  # noqa: S106
    )
