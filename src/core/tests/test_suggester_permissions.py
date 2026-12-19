"""Tests for suggester reading permission functionality."""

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
)
from core.views.polls import _get_eligible_members_for_poll

User = get_user_model()


@pytest.fixture
def admin_user(db):
    """Admin user for the book club."""
    return User.objects.create_user(
        username="admin",
        email="admin@example.com",
        password="testpass123",
    )


@pytest.fixture
def member1(db):
    """First regular member."""
    return User.objects.create_user(
        username="member1",
        email="member1@example.com",
        password="testpass123",
    )


@pytest.fixture
def member2(db):
    """Second regular member."""
    return User.objects.create_user(
        username="member2",
        email="member2@example.com",
        password="testpass123",
    )


@pytest.fixture
def member3(db):
    """Third regular member."""
    return User.objects.create_user(
        username="member3",
        email="member3@example.com",
        password="testpass123",
    )


@pytest.fixture
def club_with_members(db, admin_user, member1, member2, member3):
    """Book club with admin and three members."""
    club = BookClub.objects.create_with_admin(name="Test Club", admin_user=admin_user)
    club.add_member(user=member1, added_by_user=admin_user)
    club.add_member(user=member2, added_by_user=admin_user)
    club.add_member(user=member3, added_by_user=admin_user)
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
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.FREE
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_non_member_cannot_suggest(self, club_with_members, db):
        """Non-members cannot suggest books."""
        non_member = User.objects.create_user(
            username="nonmember",
            email="nonmember@example.com",
            password="testpass123",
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
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_who_read_last_book_can_suggest(self, club_with_members, member1, book1, admin_user):
        """Members who read the last book can suggest."""
        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Member1 has read the book (has rating)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_who_didnt_read_last_book_cannot_suggest(self, club_with_members, member1, book1, admin_user):
        """Members who didn't read the last book cannot suggest."""
        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Member1 has NOT read the book (no rating)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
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
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_meets_xy_requirement(self, club_with_members, member1, book1, book2, book3, admin_user):
        """Members who meet X of Y requirement can suggest."""
        # Set book1 as current, then close it to add to history
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book2 as current, then close it
        club_with_members.set_current_book(book=book2, set_by_user=admin_user)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book3 as current (not closed, so it's the current book)
        club_with_members.set_current_book(book=book3, set_by_user=admin_user)

        # Member1 has read 2 of 3 books
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book2, rated_by_user=member1, rating=5)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_member_doesnt_meet_xy_requirement(self, club_with_members, member1, book1, book2, book3, admin_user):
        """Members who don't meet X of Y requirement cannot suggest."""
        # Set book1 as current, then close it to add to history
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book2 as current, then close it
        club_with_members.set_current_book(book=book2, set_by_user=admin_user)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book3 as current (not closed, so it's the current book)
        club_with_members.set_current_book(book=book3, set_by_user=admin_user)

        # Member1 has only read 1 of 3 books (needs 2)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is False
        assert "must have rated at least 2" in reason.lower()
        assert "you've rated 1" in reason.lower()

    def test_proportional_requirement_with_fewer_meetings(self, club_with_members, member1, book1, admin_user):
        """Proportional requirement applies when fewer than Y books exist."""
        # Only 1 book (current book) exists (need 2/3 = 0.66 → floor = 0, so should allow)
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Member1 has read the 1 book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, _reason = club_with_members.can_user_suggest(member1)
        # 2/3 * 1 = 0.66 → floor = 0, so reading 1 book is sufficient
        assert can_suggest is True


@pytest.mark.django_db
class TestCanUserSuggestCurrentAndXOfY:
    """Test can_user_suggest with CURRENT_AND_X_OF_Y permission type."""

    def test_no_current_book_allows_suggesting(self, club_with_members, member1):
        """Members can suggest when there's no current book."""
        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_current_book_not_rated_rejects_suggestion(self, club_with_members, member1, book1, book2, admin_user):
        """Members cannot suggest if current book not rated, even if X of Y met."""
        # Set book1 as past book, member1 rated it
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        club_with_members.clear_current_book(cleared_by_user=admin_user)

        # Set book2 as current (not rated by member1)
        club_with_members.set_current_book(book=book2, set_by_user=admin_user)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y
        config.suggestor_permission_x = 1
        config.suggestor_permission_y = 2
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is False
        assert "must rate" in reason.lower()
        assert "Book 2" in reason

    def test_current_book_rated_but_xy_not_met_rejects_suggestion(
        self, club_with_members, member1, book1, book2, book3, admin_user
    ):
        """Members cannot suggest if X of Y not met, even if current book rated."""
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
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is False
        assert "at least 2" in reason.lower()
        assert "you've rated 1" in reason.lower()

    def test_both_requirements_met_allows_suggestion(self, club_with_members, member1, book1, book2, book3, admin_user):
        """Members can suggest when both current book and X of Y requirements met."""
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
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""

    def test_proportional_requirement_applies(self, club_with_members, member1, book1, admin_user):
        """Proportional requirement applies when fewer than Y books exist."""
        # Only 1 book (current book) exists
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y
        config.suggestor_permission_x = 2
        config.suggestor_permission_y = 3
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        # 2/3 * 1 = 0.66 → floor = 0, but current book is rated, so should pass
        assert can_suggest is True
        assert reason == ""

    def test_missing_config_values_allows_suggestion(self, club_with_members, member1):
        """Missing X or Y values allow suggesting by default."""
        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y
        config.suggestor_permission_x = None
        config.suggestor_permission_y = None
        config.save()

        can_suggest, reason = club_with_members.can_user_suggest(member1)
        assert can_suggest is True
        assert reason == ""


# ============================================================================
# _get_eligible_members_for_poll() Tests
# ============================================================================


@pytest.mark.django_db
class TestEligibleMembersForPoll:
    """Test eligibility filtering for poll suggesters."""

    def test_free_permission_all_members_eligible(self, club_with_members, member1, member2, member3):
        """All members are eligible with FREE permission."""
        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.FREE
        config.save()

        eligible = _get_eligible_members_for_poll(club_with_members)
        eligible_ids = {u.id for u in eligible}

        assert member1.id in eligible_ids
        assert member2.id in eligible_ids
        assert member3.id in eligible_ids

    def test_read_last_book_keeps_members_still_reading(
        self, club_with_members, member1, member2, member3, book1, admin_user
    ):
        """Members who haven't rated the current book stay eligible, since a promise to finish it lets them suggest."""
        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Only member1 and member2 have rated the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member2, rating=5)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        config.save()

        eligible = _get_eligible_members_for_poll(club_with_members)
        eligible_ids = {u.id for u in eligible}

        assert member1.id in eligible_ids
        assert member2.id in eligible_ids
        assert member3.id in eligible_ids

    def test_read_x_of_y_filters_members(self, club_with_members, member1, member2, member3, book1, admin_user):
        """Under "X of Y" a promise doesn't help, so only members who rated enough books are eligible."""
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member2, rating=5)

        config = club_with_members.get_configuration()
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y
        config.suggestor_permission_x = 1
        config.suggestor_permission_y = 1
        config.save()

        eligible_ids = {u.id for u in _get_eligible_members_for_poll(club_with_members)}

        assert member1.id in eligible_ids
        assert member2.id in eligible_ids
        assert member3.id not in eligible_ids

    def test_rotation_and_reading_requirements_combined(
        self, club_with_members, admin_user, member1, member2, member3, book1
    ):
        """Rotation + reading requirements work with AND logic."""
        # Enable rotation
        config = club_with_members.get_configuration()
        rotation = config.enable_rotation(enabled_by=admin_user)

        # Remove member3 from rotation
        member3_rotation_membership = rotation.rotation_memberships.get(membership__user=member3)
        rotation.remove_member(member3_rotation_membership.membership, removed_by=admin_user)

        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Member1 and member3 have rated the book, but member2 hasn't
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member3, rating=5)

        # Set READ_LAST_BOOK requirement
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        config.save()

        eligible = _get_eligible_members_for_poll(club_with_members)
        eligible_ids = {u.id for u in eligible}

        # Rotation still applies; not having rated yet doesn't, since a promise lets members suggest
        assert member1.id in eligible_ids
        assert member2.id in eligible_ids  # In rotation, can suggest by promising to finish the book
        assert member3.id not in eligible_ids  # Rated book but not in rotation

    def test_bad_standing_and_reading_requirements_combined(
        self, club_with_members, member1, member2, member3, book1, admin_user
    ):
        """Bad standing + reading requirements both apply."""
        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # All members have rated the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member2, rating=5)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member3, rating=3)

        # Member2 is in bad standing
        membership2 = club_with_members.memberships.get(user=member2)
        membership2.status = BookClubMembership.Status.BAD
        membership2.save()

        config = club_with_members.get_configuration()
        config.restrict_suggesting_bad_standing = True
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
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

    def test_admin_controlled_bypasses_reading_requirements(self, club_with_members, admin_user, book1):
        """Admins can add options even without meeting reading requirements (to add on behalf of members)."""
        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Admin hasn't rated the book

        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        config.save()

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # Admin can always add options regardless of reading requirements
        can_add = poll.can_user_add_option(admin_user)
        assert can_add is True

    def test_admin_controlled_allows_managers(self, club_with_members, admin_user, member1):
        """Managers can add options in ADMIN_CONTROLLED mode."""
        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        config.save()

        # Promote member1 to manager
        membership = club_with_members.memberships.get(user=member1)
        membership.make_manager(changed_by_user=admin_user)

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # Manager can add option
        can_add = poll.can_user_add_option(member1)
        assert can_add is True

    def test_admin_controlled_blocks_regular_members(self, club_with_members, admin_user, member1):
        """Regular members cannot add options in ADMIN_CONTROLLED mode."""
        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        config.save()

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # Regular member cannot add option
        can_add = poll.can_user_add_option(member1)
        assert can_add is False

    def test_one_per_member_respects_reading_requirements(self, club_with_members, member1, member2, book1, admin_user):
        """ONE_PER_MEMBER mode respects reading requirements."""
        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Only member1 has rated the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        config.save()

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # Member1 can add (rated the book)
        can_add_m1 = poll.can_user_add_option(member1)
        assert can_add_m1 is True

        # Member2 cannot add (hasn't rated the book)
        can_add_m2 = poll.can_user_add_option(member2)
        assert can_add_m2 is False

    def test_pick_x_respects_reading_requirements(self, club_with_members, member1, member2, book1, admin_user):
        """PICK_X mode respects reading requirements."""
        # Set current book
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)

        # Only member1 has rated the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)

        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        config.poll_suggestor_x = 2
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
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

        # Member1 can add (in selected AND rated the book)
        can_add_m1 = poll.can_user_add_option(member1)
        assert can_add_m1 is True

        # Member2 cannot add (in selected but hasn't rated the book)
        can_add_m2 = poll.can_user_add_option(member2)
        assert can_add_m2 is False


# ============================================================================
# BookClub.is_user_eligible_for_rotation() Tests
# ============================================================================


@pytest.mark.django_db
class TestIsUserEligibleForRotation:
    """Test is_user_eligible_for_rotation helper method."""

    def test_returns_true_when_rotation_disabled(self, club_with_members, member1):
        """All members eligible when rotation is disabled."""
        config = club_with_members.get_configuration()
        config.rotation_enabled = False
        config.save()

        assert club_with_members.is_user_eligible_for_rotation(member1) is True

    def test_returns_true_when_no_active_rotation(self, club_with_members, member1):
        """All members eligible when rotation enabled but no active rotation exists."""
        config = club_with_members.get_configuration()
        config.rotation_enabled = True
        config.save()
        # No rotation started yet

        assert club_with_members.is_user_eligible_for_rotation(member1) is True

    def test_returns_true_when_member_in_rotation(self, club_with_members, admin_user, member1):
        """Returns True for members in the active rotation."""
        config = club_with_members.get_configuration()
        config.enable_rotation(enabled_by=admin_user)

        assert club_with_members.is_user_eligible_for_rotation(member1) is True

    def test_returns_false_when_member_out_of_rotation(self, club_with_members, admin_user, member1):
        """Returns False for members removed from the active rotation."""
        config = club_with_members.get_configuration()
        rotation = config.enable_rotation(enabled_by=admin_user)

        # Remove member1 from rotation
        member1_rotation_membership = rotation.rotation_memberships.get(membership__user=member1)
        rotation.remove_member(member1_rotation_membership.membership, removed_by=admin_user)

        assert club_with_members.is_user_eligible_for_rotation(member1) is False

    def test_returns_false_for_non_member(self, club_with_members, admin_user):
        """Returns False for non-members even if rotation is enabled."""
        non_member = User.objects.create_user(
            username="nonmember",
            email="nonmember@example.com",
            password="testpass123",
        )

        config = club_with_members.get_configuration()
        config.enable_rotation(enabled_by=admin_user)

        assert club_with_members.is_user_eligible_for_rotation(non_member) is False


# ============================================================================
# BookClubPoll.can_user_add_option() with Rotation Tests
# ============================================================================


@pytest.mark.django_db
class TestCanUserAddOptionWithRotation:
    """Test can_user_add_option with rotation enabled."""

    def test_one_per_member_respects_rotation(self, club_with_members, admin_user, member1, member2, member3):
        """ONE_PER_MEMBER mode respects rotation status."""
        # Enable rotation
        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        rotation = config.enable_rotation(enabled_by=admin_user)

        # Remove member3 from rotation
        member3_rotation_membership = rotation.rotation_memberships.get(membership__user=member3)
        rotation.remove_member(member3_rotation_membership.membership, removed_by=admin_user)

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # member1 (in rotation) can add
        assert poll.can_user_add_option(member1) is True

        # member2 (in rotation) can add
        assert poll.can_user_add_option(member2) is True

        # member3 (out of rotation) cannot add
        assert poll.can_user_add_option(member3) is False

    def test_one_per_member_allows_all_when_rotation_disabled(
        self, club_with_members, admin_user, member1, member2, member3
    ):
        """ONE_PER_MEMBER allows all members when rotation is disabled."""
        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        config.rotation_enabled = False
        config.save()

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # All members can add
        assert poll.can_user_add_option(member1) is True
        assert poll.can_user_add_option(member2) is True
        assert poll.can_user_add_option(member3) is True

    def test_one_per_member_allows_all_when_no_active_rotation(
        self, club_with_members, admin_user, member1, member2, member3
    ):
        """ONE_PER_MEMBER allows all members when rotation enabled but no active rotation."""
        config = club_with_members.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        config.rotation_enabled = True
        config.save()
        # No rotation started

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # All members can add
        assert poll.can_user_add_option(member1) is True
        assert poll.can_user_add_option(member2) is True
        assert poll.can_user_add_option(member3) is True

    def test_one_per_member_rotation_and_reading_requirements_combined(
        self, club_with_members, admin_user, member1, member2, member3, book1
    ):
        """Rotation AND reading requirements work together for ONE_PER_MEMBER."""
        # Enable rotation
        config = club_with_members.get_configuration()
        rotation = config.enable_rotation(enabled_by=admin_user)

        # Remove member3 from rotation
        member3_rotation_membership = rotation.rotation_memberships.get(membership__user=member3)
        rotation.remove_member(member3_rotation_membership.membership, removed_by=admin_user)

        # Set current book and configure reading requirement
        club_with_members.set_current_book(book=book1, set_by_user=admin_user)
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        config.save()

        # Only member1 has rated the book
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member1, rating=4)
        # member3 also rated the book (but is out of rotation)
        BookClubRating.objects.create(book_club=club_with_members, book=book1, rated_by_user=member3, rating=5)

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # member1: in rotation AND rated book -> CAN add
        assert poll.can_user_add_option(member1) is True

        # member2: in rotation but hasn't rated -> CANNOT add
        assert poll.can_user_add_option(member2) is False

        # member3: rated book but out of rotation -> CANNOT add
        assert poll.can_user_add_option(member3) is False

    def test_one_per_member_rotation_and_bad_standing_combined(
        self, club_with_members, admin_user, member1, member2, member3
    ):
        """Rotation AND bad standing restrictions work together for ONE_PER_MEMBER."""
        # Enable rotation
        config = club_with_members.get_configuration()
        rotation = config.enable_rotation(enabled_by=admin_user)

        # Remove member3 from rotation
        member3_rotation_membership = rotation.rotation_memberships.get(membership__user=member3)
        rotation.remove_member(member3_rotation_membership.membership, removed_by=admin_user)

        # Put member2 in bad standing
        membership2 = club_with_members.memberships.get(user=member2)
        membership2.status = BookClubMembership.Status.BAD
        membership2.save()

        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        config.restrict_suggesting_bad_standing = True
        config.save()

        # Create poll
        poll = BookClubPoll.objects.create_poll(
            book_club=club_with_members,
            owned_by_user=admin_user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=7),
        )

        # member1: in rotation AND good standing -> CAN add
        assert poll.can_user_add_option(member1) is True

        # member2: in rotation but bad standing -> CANNOT add
        assert poll.can_user_add_option(member2) is False

        # member3: good standing but out of rotation -> CANNOT add
        assert poll.can_user_add_option(member3) is False
