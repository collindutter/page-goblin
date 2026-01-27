"""API test fixtures."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone
from ninja_jwt.tokens import RefreshToken

from core.models import Book, BookClub, BookClubPoll, BookClubPollOption

User = get_user_model()


@pytest.fixture
def api_user(db):
    """User for API testing."""
    return User.objects.create_user(
        username="apiuser",
        email="api@example.com",
        password="testpass123",  # noqa: S106
        first_name="API",
        last_name="User",
    )


@pytest.fixture
def other_api_user(db):
    """Another user for API testing."""
    return User.objects.create_user(
        username="otherapiuser",
        email="other-api@example.com",
        password="testpass123",  # noqa: S106
        first_name="Other",
        last_name="APIUser",
    )


@pytest.fixture
def api_client():
    """Django test client for API requests."""
    return Client()


@pytest.fixture
def auth_headers(api_user):
    """Authentication headers with JWT token."""
    refresh = RefreshToken.for_user(api_user)
    return {"HTTP_AUTHORIZATION": f"Bearer {refresh.access_token}"}


@pytest.fixture
def other_auth_headers(other_api_user):
    """Authentication headers for other user."""
    refresh = RefreshToken.for_user(other_api_user)
    return {"HTTP_AUTHORIZATION": f"Bearer {refresh.access_token}"}


@pytest.fixture
def api_book_club(db, api_user):
    """Book club with api_user as admin."""
    return BookClub.objects.create_with_admin(name="API Test Book Club", admin_user=api_user)


@pytest.fixture
def api_book(db):
    """A book for API testing."""
    return Book.objects.create(title="API Test Book", author="API Author")


@pytest.fixture
def api_second_book(db):
    """Another book for API testing."""
    return Book.objects.create(title="Second API Book", author="Second Author")


@pytest.fixture
def api_draft_poll(db, api_book_club, api_user):
    """A draft poll for API testing."""
    return BookClubPoll.objects.create_poll(
        book_club=api_book_club,
        owned_by_user=api_user,
        voting_type=BookClubPoll.VotingType.STANDARD,
        poll_opens_at=timezone.now() + timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Draft Poll",
    )


@pytest.fixture
def api_active_poll(db, api_book_club, api_user, api_book, api_second_book):
    """An active poll with options for voting tests."""
    poll = BookClubPoll.objects.create(
        book_club=api_book_club,
        owned_by_user=api_user,
        voting_type=BookClubPoll.VotingType.STANDARD,
        status=BookClubPoll.Status.ACTIVE,
        poll_opens_at=timezone.now() - timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Active Poll",
    )
    BookClubPollOption.objects.create(poll=poll, book=api_book, option_index=1, added_by_user=api_user)
    BookClubPollOption.objects.create(poll=poll, book=api_second_book, option_index=2, added_by_user=api_user)
    return poll
