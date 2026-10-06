"""Shared test fixtures for smoke tests."""

from datetime import time, timedelta
from uuid import UUID

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from django.utils import timezone

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    Meeting,
    MeetingProposal,
)

User = get_user_model()


# ============================================================================
# User Fixtures
# ============================================================================


@pytest.fixture
def user(db):
    """Regular authenticated user (will be admin of test book club)."""
    return User.objects.create_user(
        username="testuser",
        email="test@example.com",
        password="testpass123",
        first_name="Test",
        last_name="User",
    )


@pytest.fixture
def other_user(db):
    """Another user for permission testing."""
    return User.objects.create_user(
        username="otheruser",
        email="other@example.com",
        password="testpass123",
        first_name="Other",
        last_name="User",
    )


# ============================================================================
# Book Club Fixtures with Permissions
# ============================================================================


@pytest.fixture
def book_club(db, user):
    """Book club with 'user' as admin member.

    Permissions are assigned automatically via role-based groups.
    """
    return BookClub.objects.create_with_admin(name="Test Book Club", admin_user=user)


@pytest.fixture
def membership(db, user, book_club):
    """Admin membership for 'user' in 'book_club'."""
    return BookClubMembership.objects.get(user=user, book_club=book_club)


@pytest.fixture
def other_membership(db, other_user, book_club):
    """Regular (non-admin) membership for 'other_user'.

    Has view permission but not manage permission (via member role).
    """
    membership, _ = book_club.add_member(user=other_user, added_by_user=book_club.memberships.first().user)
    return membership


# ============================================================================
# Book Fixtures
# ============================================================================


@pytest.fixture
def book(db):
    """A book in the system."""
    return Book.objects.create(title="Test Book", author="Test Author", url="https://example.com/book")


@pytest.fixture
def second_book(db):
    """Another book for testing multiple books."""
    return Book.objects.create(title="Second Test Book", author="Another Author", url="https://example.com/book2")


# ============================================================================
# Meeting Fixtures
# ============================================================================


@pytest.fixture
def meeting(db, book_club, book, user):
    """A past meeting (for rating tests)."""
    return Meeting.objects.create(
        book_club=book_club,
        book=book,
        in_charge_user=user,
        meeting_at=timezone.now() - timedelta(days=7),
        meeting_location="Test Location",
    )


@pytest.fixture
def upcoming_meeting(db, book_club, book, user):
    """A future meeting."""
    return Meeting.objects.create(
        book_club=book_club,
        book=book,
        in_charge_user=user,
        meeting_at=timezone.now() + timedelta(days=7),
        meeting_location="Test Location",
    )


# ============================================================================
# Poll Fixtures
# ============================================================================


@pytest.fixture
def poll(db, book_club, user):
    """A draft poll (before voting opens)."""
    return BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() + timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Test Poll",
    )


@pytest.fixture
def active_poll(db, book_club, user):
    """An active poll (voting is open)."""
    return BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() - timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Active Poll",
    )


@pytest.fixture
def poll_option(db, poll, book):
    """A poll option."""
    return BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=poll.owned_by_user)


@pytest.fixture
def poll_with_options(db, poll, book, second_book):
    """A poll with multiple options for voting tests."""
    BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=poll.owned_by_user)
    BookClubPollOption.objects.create(poll=poll, book=second_book, option_index=2, added_by_user=poll.owned_by_user)
    return poll


# ============================================================================
# Meeting Proposal Fixtures
# ============================================================================


@pytest.fixture
def meeting_proposal(db, book_club, user):
    """An open meeting proposal."""
    start_date = timezone.now().date()
    selected_dates = [(start_date + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(6)]
    return MeetingProposal.objects.create_with_slots(
        book_club=book_club,
        created_by=user,
        title="Test Proposal",
        description="Test description",
        selected_dates=selected_dates,
        time_start=time(19, 0),
        time_end=time(21, 0),
        closes_at=timezone.now() + timedelta(days=1),
    )


# ============================================================================
# Configuration Fixtures
# ============================================================================


@pytest.fixture
def book_club_config(db, book_club):
    """Configuration for book club."""
    config, _ = BookClubConfiguration.objects.get_or_create(book_club=book_club)
    return config


@pytest.fixture
def rotation(db, book_club, user, book_club_config):
    """Active rotation for book club."""
    book_club_config.enable_rotation(enabled_by=user)
    return book_club.get_active_rotation()


# ============================================================================
# Async Client Fixture
# ============================================================================


@pytest.fixture
def async_client():
    """Async client for testing async views (SSE streams)."""
    return AsyncClient()


@pytest.fixture(params=["distinct_set_at", "equal_set_at"])
def repeated_reading_history(request, user, book_club, book):
    """Two periods for one book; date wins over UUID, then higher UUID breaks equal-date ties."""
    now = timezone.now()
    older = BookClubCurrentBookHistory.objects.create(
        id=UUID(int=2), book_club=book_club, book=book, set_by_user=user, closed_at=now - timedelta(days=8)
    )
    tied = request.param == "equal_set_at"
    latest = BookClubCurrentBookHistory.objects.create(
        id=UUID(int=3 if tied else 1),
        book_club=book_club,
        book=book,
        set_by_user=user,
        closed_at=now - timedelta(days=1),
    )
    BookClubCurrentBookHistory.objects.filter(pk=older.pk).update(set_at=now - timedelta(days=3 if tied else 10))
    BookClubCurrentBookHistory.objects.filter(pk=latest.pk).update(set_at=now - timedelta(days=3))
    latest.refresh_from_db()
    return latest
