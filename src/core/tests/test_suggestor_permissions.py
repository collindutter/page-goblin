"""Tests for suggestor reading permission functionality."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubRating,
    Meeting,
)
from core.views.polls import _get_eligible_members_for_poll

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
# BookClub.can_user_suggest() Tests
# ============================================================================


@pytest.mark.django_db
class TestCanUserSuggestFreePermission:
    """Test can_user_suggest with FREE permission type (default)."""

    def test_member_can_suggest_with_free_permission(self, club_with_members, member1):
        """All members can suggest with FREE permission."""
        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.FREE
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_non_member_cannot_suggest(self, club_with_members, db):
        """Non-members cannot suggest books."""
        non_member = User.objects.create_user(
            username="nonmember",
            email="nonmember@example.com",
            password="testpass123",  # noqa: S106
        )

        can_suggest, reason = club_with_members.can_user_suggest(non_member)
        assert can_suggest is False
        assert "must be a member" in reason.lower()

    def test_bad_standing_member_restricted(self, club_with_members, member1):
        """Bad standing members are restricted when configured."""
        config = club_with_members.get_configuration()
        config.restrict_suggesting_bad_standing = True
        config.save()

        membership = club_with_members.memberships.get(user=member1)
        membership.status = BookClubMembership.Status.BAD
        membership.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is False
        assert "bad standing" in reason.lower()


@pytest.mark.django_db
class TestCanUserSuggestReadLastBook:
    """Test can_user_suggest with READ_LAST_BOOK permission type."""

    def test_no_past_meetings_allows_suggesting(self, club_with_members, member1):
        """Members can suggest when no past meetings exist."""
        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_who_read_last_book_can_suggest(self, club_with_members, member1, book1, admin_user):
        """Members who read the last book can suggest."""
        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Member1 has read the book (has rating)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_who_didnt_read_last_book_cannot_suggest(self, club_with_members, member1, book1, admin_user):
        """Members who didn't read the last book cannot suggest."""
        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Member1 has NOT read the book (no rating)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is False
        assert "must rate" in reason.lower()
        assert book1.title in reason


@pytest.mark.django_db
class TestCanUserSuggestReadXOfY:
    """Test can_user_suggest with READ_X_OF_Y permission type."""

    def test_no_past_meetings_allows_suggesting(self, club_with_members, member1):
        """Members can suggest when no past meetings exist."""
        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_meets_xy_requirement(self, club_with_members, member1, book1, book2, book3, admin_user):  # noqa: PLR0913
        """Members who meet X of Y requirement can suggest."""
        # Create 3 past meetings
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=21),
            meeting_location="Test Location",
        )
        Meeting.objects.create(
            book_club=club_with_members,
            book=book2,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=14),
            meeting_location="Test Location",
        )
        Meeting.objects.create(
            book_club=club_with_members,
            book=book3,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Member1 has read 2 of 3 books
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book2, rated_by_user=member1, rating=5)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_doesnt_meet_xy_requirement(self, club_with_members, member1, book1, book2, book3, admin_user):  # noqa: PLR0913
        """Members who don't meet X of Y requirement cannot suggest."""
        # Create 3 past meetings
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=21),
            meeting_location="Test Location",
        )
        Meeting.objects.create(
            book_club=club_with_members,
            book=book2,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=14),
            meeting_location="Test Location",
        )
        Meeting.objects.create(
            book_club=club_with_members,
            book=book3,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Member1 has only read 1 of 3 books (needs 2)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is False
        assert "must have rated at least 2" in reason.lower()
        assert "you've rated 1" in reason.lower()

    def test_proportional_requirement_with_fewer_meetings(self, club_with_members, member1, book1, admin_user):
        """Proportional requirement applies when fewer than Y meetings exist."""
        # Only 1 past meeting (need 2/3 = 0.66 → floor = 0, so should allow)
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Member1 has read the 1 book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, _reason = club_with_members.can_user_suggest(member1)
        # 2/3 * 1 = 0.66 → floor = 0, so reading 1 book is sufficient
        assert can_suggest is True


# ============================================================================
# _get_eligible_members_for_poll() Tests
# ============================================================================


@pytest.mark.django_db
class TestEligibleMembersForPoll:
    """Test eligibility filtering for poll suggestors."""

    def test_free_permission_all_members_eligible(self, club_with_members, member1, member2, member3):
        """All members are eligible with FREE permission."""
        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.FREE
        config.save()

        eligible = _get_eligible_members_for_poll(club_with_members)
        eligible_ids = {u.id for u in eligible}

        assert member1.id in eligible_ids
        assert member2.id in eligible_ids
        assert member3.id in eligible_ids

    def test_read_last_book_filters_members(self, club_with_members, member1, member2, member3, book1, admin_user):  # noqa: PLR0913
        """Only members who read last book are eligible."""
        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Only member1 and member2 have read the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member2, rating=5)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        eligible = _get_eligible_members_for_poll(club_with_members)
        eligible_ids = {u.id for u in eligible}

        assert member1.id in eligible_ids
        assert member2.id in eligible_ids
        assert member3.id not in eligible_ids

    def test_rotation_and_reading_requirements_combined(  # noqa: PLR0913
        self, club_with_members, admin_user, member1, member2, member3, book1
    ):
        """Rotation + reading requirements work with AND logic."""
        # Enable rotation
        config = club_with_members.get_configuration()
        rotation = config.enable_rotation(enabled_by=admin_user)

        # Remove member3 from rotation
        member3_rotation_membership = rotation.rotation_memberships.get(membership__user=member3)
        rotation.remove_member(member3_rotation_membership.membership, removed_by=admin_user)

        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Member1 and member3 have read the book, but member2 hasn't
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member3, rating=5)

        # Set READ_LAST_BOOK requirement
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        eligible = _get_eligible_members_for_poll(club_with_members)
        eligible_ids = {u.id for u in eligible}

        # Only member1 is: in rotation AND has read the book
        assert member1.id in eligible_ids
        assert member2.id not in eligible_ids  # In rotation but hasn't read
        assert member3.id not in eligible_ids  # Read book but not in rotation

    def test_bad_standing_and_reading_requirements_combined(  # noqa: PLR0913
        self, club_with_members, member1, member2, member3, book1, admin_user
    ):
        """Bad standing + reading requirements both apply."""
        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # All members have read the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member2, rating=5)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member3, rating=3)

        # Member2 is in bad standing
        membership2 = club_with_members.memberships.get(user=member2)
        membership2.status = BookClubMembership.Status.BAD
        membership2.save()

        config = club_with_members.get_configuration()
        config.restrict_suggesting_bad_standing = True
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        eligible = _get_eligible_members_for_poll(club_with_members)
        eligible_ids = {u.id for u in eligible}

        assert member1.id in eligible_ids
        assert member2.id not in eligible_ids  # Bad standing
        assert member3.id in eligible_ids


# ============================================================================
# BookClubPoll.can_user_add_option() Tests
# ============================================================================


@pytest.mark.django_db
class TestCanUserAddOptionWithReadingRequirements:
    """Test can_user_add_option with reading requirements."""

    def test_admin_controlled_respects_reading_requirements(self, club_with_members, admin_user, book1):
        """Admins must meet reading requirements in ADMIN_CONTROLLED mode."""
        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Admin hasn't read the book

        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggestorType.ADMIN_CONTROLLED
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # Admin cannot add option because they haven't read the last book
        can_add = poll.can_user_add_option(admin_user)
        assert can_add is False

    def test_one_per_member_respects_reading_requirements(self, club_with_members, member1, member2, book1, admin_user):
        """ONE_PER_MEMBER mode respects reading requirements."""
        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Only member1 has read the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggestorType.ONE_PER_MEMBER
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # Member1 can add (read the book)
        can_add_m1 = poll.can_user_add_option(member1)
        assert can_add_m1 is True

        # Member2 cannot add (hasn't read the book)
        can_add_m2 = poll.can_user_add_option(member2)
        assert can_add_m2 is False

    def test_pick_x_respects_reading_requirements(self, club_with_members, member1, member2, book1, admin_user):
        """PICK_X mode respects reading requirements."""
        # Create past meeting
        Meeting.objects.create(
            book_club=club_with_members,
            book=book1,
            in_charge_user=admin_user,
            meeting_at=timezone.now() - timedelta(days=7),
            meeting_location="Test Location",
        )

        # Only member1 has read the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggestorType.PICK_X
        config.poll_suggestor_x = 2
        config.suggestor_permission_type = BookClubConfiguration.SuggestorPermissionType.READ_LAST_BOOK
        config.save()

        # Create poll and select both member1 and member2
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )
        poll.selected_suggestors.add(member1, member2)

        # Member1 can add (in selected AND read the book)
        can_add_m1 = poll.can_user_add_option(member1)
        assert can_add_m1 is True

        # Member2 cannot add (in selected but hasn't read the book)
        can_add_m2 = poll.can_user_add_option(member2)
        assert can_add_m2 is False
