"""Tests for CURRENT_AND_X_OF_Y voting permission functionality."""

import pytest
from django.contrib.auth import get_user_model

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubRating,
)

User = get_user_model()


@pytest.fixture
def admin_user(db):
    """Admin user for the book club."""
    return User.objects.create_user(
        username="admin",
        email="admin@example.com",
        password="testpass123",  # noqa: S106
    )


@pytest.fixture
def member1(db):
    """First regular member."""
    return User.objects.create_user(
        username="member1",
        email="member1@example.com",
        password="testpass123",  # noqa: S106
    )


@pytest.fixture
def member2(db):
    """Second regular member."""
    return User.objects.create_user(
        username="member2",
        email="member2@example.com",
        password="testpass123",  # noqa: S106
    )


@pytest.fixture
def member3(db):
    """Third regular member."""
    return User.objects.create_user(
        username="member3",
        email="member3@example.com",
        password="testpass123",  # noqa: S106
    )


@pytest.fixture
def club_with_members(db, admin_user, member1, member2, member3):
    """Book club with admin and three members."""
    club = BookClub.objects.create_with_admin(name="Test Club", admin_user=admin_user)
    club.add_member(user=member1, is_admin=False, added_by_user=admin_user)
    club.add_member(user=member2, is_admin=False, added_by_user=admin_user)
    club.add_member(user=member3, is_admin=False, added_by_user=admin_user)
    return club


@pytest.fixture
def book1(db):
    """First test book."""
    return Book.objects.create(title="Book 1", author="Author 1", url="https://example.com/book1")


@pytest.fixture
def book2(db):
    """Second test book."""
    return Book.objects.create(title="Book 2", author="Author 2", url="https://example.com/book2")


@pytest.fixture
def book3(db):
    """Third test book."""
    return Book.objects.create(title="Book 3", author="Author 3", url="https://example.com/book3")


# ============================================================================
# BookClub.can_user_vote() Tests for CURRENT_AND_X_OF_Y
# ============================================================================


@pytest.mark.django_db
class TestCanUserVoteCurrentAndXOfY:
    """Test can_user_vote with CURRENT_AND_X_OF_Y permission type."""

    def test_no_current_book_allows_voting(self, club_with_members, member1):
        """Members can vote when there's no current book."""
        config = club_with_members.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y
        config.voting_permission_x = 2
        config.voting_permission_y = 3
        config.save()

        can_vote, reason = club_with_members.can_user_vote(member1)
        assert can_vote is True
        assert reason == ""

    def test_current_book_not_rated_rejects_vote(self, club_with_members, member1, book1, book2, admin_user):
        """Members cannot vote if current book not rated, even if X of Y met."""
        # Set book1 as past book, member1 rated it
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book2 as current (not rated by member1)
        club_with_members.set_current_book(book=book2, set_by_user=admin_user)

        config = club_with_members.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y
        config.voting_permission_x = 1
        config.voting_permission_y = 2
        config.save()

        can_vote, reason = club_with_members.can_user_vote(member1)
        assert can_vote is False
        assert "must rate" in reason.lower()
        assert "Book 2" in reason

    def test_current_book_rated_but_xy_not_met_rejects_vote(  # noqa: PLR0913
        self, club_with_members, member1, book1, book2, book3, admin_user
    ):
        """Members cannot vote if X of Y not met, even if current book rated."""
        # Set book1 as past book (member1 did NOT rate it)
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book2 as past book (member1 did NOT rate it)
        club_with_members.set_current_book(book=book2, set_by_user=admin_user)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book3 as current (member1 rated it)
        club_with_members.set_current_book(book=book3, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book3, rated_by_user=member1, rating=5)

        config = club_with_members.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y
        config.voting_permission_x = 2
        config.voting_permission_y = 3
        config.save()

        can_vote, reason = club_with_members.can_user_vote(member1)
        assert can_vote is False
        assert "at least 2" in reason.lower()
        assert "you've rated 1" in reason.lower()

    def test_both_requirements_met_allows_vote(self, club_with_members, member1, book1, book2, book3, admin_user):  # noqa: PLR0913
        """Members can vote when both current book and X of Y requirements met."""
        # Set book1 as past book, member1 rated it
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book2 as past book, member1 rated it
        club_with_members.set_current_book(book=book2, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book2, rated_by_user=member1, rating=3)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book3 as current, member1 rated it
        club_with_members.set_current_book(book=book3, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book3, rated_by_user=member1, rating=5)

        config = club_with_members.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y
        config.voting_permission_x = 2
        config.voting_permission_y = 3
        config.save()

        can_vote, reason = club_with_members.can_user_vote(member1)
        assert can_vote is True
        assert reason == ""

    def test_proportional_requirement_applies(self, club_with_members, member1, book1, admin_user):
        """Proportional requirement applies when fewer than Y books exist."""
        # Only 1 book (current book) exists
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y
        config.voting_permission_x = 2
        config.voting_permission_y = 3
        config.save()

        can_vote, reason = club_with_members.can_user_vote(member1)
        # 2/3 * 1 = 0.66 → floor = 0, but current book is rated, so should pass
        assert can_vote is True
        assert reason == ""

    def test_missing_config_values_allows_vote(self, club_with_members, member1):
        """Missing X or Y values allow voting by default."""
        config = club_with_members.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y
        config.voting_permission_x = None
        config.voting_permission_y = None
        config.save()

        can_vote, reason = club_with_members.can_user_vote(member1)
        assert can_vote is True
        assert reason == ""
