"""Tests for role-based permissions (Admin, Manager, Member).

These tests verify that:
- Members can only view content
- Managers can manage polls, meetings, and current book (but not members or settings)
- Admins can manage everything
- Superusers are still restricted by their role in the book club
"""

import json
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import BookClubMembership

User = get_user_model()


# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture
def manager_user(db):
    """A user who will be a manager in the book club."""
    return User.objects.create_user(
        username="manageruser",
        email="manager@example.com",
        password="testpass123",  # noqa: S106
        first_name="Manager",
        last_name="User",
    )


@pytest.fixture
def manager_membership(db, manager_user, book_club, user):
    """Manager membership for 'manager_user' in 'book_club'."""
    membership, _ = book_club.add_member(user=manager_user, added_by_user=user)
    membership.make_manager(changed_by_user=user)
    return membership


@pytest.fixture
def superuser_manager(db):
    """A superuser who will only have manager role (not admin) in a book club."""
    return User.objects.create_superuser(
        username="superuser_manager",
        email="superuser_manager@example.com",
        password="testpass123",  # noqa: S106
        first_name="Super",
        last_name="Manager",
    )


@pytest.fixture
def superuser_manager_membership(db, superuser_manager, book_club, user):
    """Manager membership for a superuser - tests that superusers are still restricted by role."""
    membership, _ = book_club.add_member(user=superuser_manager, added_by_user=user)
    membership.make_manager(changed_by_user=user)
    return membership


@pytest.fixture
def superuser_member(db):
    """A superuser who will only have member role (not admin/manager) in a book club."""
    return User.objects.create_superuser(
        username="superuser_member",
        email="superuser_member@example.com",
        password="testpass123",  # noqa: S106
        first_name="Super",
        last_name="Member",
    )


@pytest.fixture
def superuser_member_membership(db, superuser_member, book_club, user):
    """Member (non-admin, non-manager) membership for a superuser."""
    membership, _ = book_club.add_member(user=superuser_member, added_by_user=user)
    # No role promotion - stays as regular member
    return membership


@pytest.fixture
def third_user(db):
    """A third user for testing member addition."""
    return User.objects.create_user(
        username="thirduser",
        email="third@example.com",
        password="testpass123",  # noqa: S106
        first_name="Third",
        last_name="User",
    )


# ============================================================================
# Member Permission Tests
# ============================================================================


class TestMemberPermissions:
    """Tests that regular members have limited permissions."""

    def test_member_can_view_book_club(self, client, other_user, book_club, other_membership):
        """Test that a regular member can view the book club."""
        client.force_login(other_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_member_cannot_create_poll(self, client, other_user, book_club, other_membership):
        """Test that a regular member cannot create a poll."""
        client.force_login(other_user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FORBIDDEN, HTTPStatus.FOUND)

    def test_member_cannot_create_meeting_proposal(self, client, other_user, book_club, other_membership):
        """Test that a regular member cannot create a meeting proposal."""
        client.force_login(other_user)
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FORBIDDEN, HTTPStatus.FOUND)

    def test_member_cannot_set_current_book(self, client, other_user, book_club, book, other_membership):
        """Test that a regular member cannot set the current book."""
        client.force_login(other_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.patch(
            url,
            data=json.dumps({"current_book": str(book.id)}),
            content_type="application/json",
        )
        # Should get error message about lack of permission
        assert response.status_code == HTTPStatus.OK
        assert b"permission" in response.content.lower() or b"don&#x27;t have" in response.content

    def test_member_cannot_add_member(self, client, other_user, third_user, book_club, other_membership):
        """Test that a regular member cannot add other members."""
        client.force_login(other_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"username": third_user.username})
        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_member_cannot_access_config_edit(self, client, other_user, book_club, other_membership):
        """Test that a regular member cannot POST to config (but can access for 'leave' feature)."""
        client.force_login(other_user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        # POST should be rejected (can_manage check fails)
        response = client.post(url, data={"name": "Hacked Name"})
        # Should redirect with error message since they can't manage
        assert response.status_code == HTTPStatus.FOUND


# ============================================================================
# Manager Permission Tests
# ============================================================================


class TestManagerPermissions:
    """Tests that managers can manage polls/meetings but not members/settings."""

    def test_manager_can_view_book_club(self, client, manager_user, book_club, manager_membership):
        """Test that a manager can view the book club."""
        client.force_login(manager_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_manager_can_create_poll(self, client, manager_user, book_club, manager_membership):
        """Test that a manager can create a poll."""
        client.force_login(manager_user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_manager_can_create_meeting_proposal(self, client, manager_user, book_club, manager_membership):
        """Test that a manager can create a meeting proposal."""
        client.force_login(manager_user)
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_manager_can_set_current_book(self, client, manager_user, book_club, book, manager_membership):
        """Test that a manager can set the current book."""
        client.force_login(manager_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.patch(
            url,
            data=json.dumps({"current_book": str(book.id)}),
            content_type="application/json",
        )
        assert response.status_code == HTTPStatus.OK
        # Refresh from DB and check current book was set
        book_club.refresh_from_db()
        assert book_club.current_book == book

    def test_manager_cannot_add_member(self, client, manager_user, third_user, book_club, manager_membership):
        """Test that a manager cannot add other members."""
        client.force_login(manager_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"username": third_user.username})
        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_manager_cannot_remove_member(  # noqa: PLR0913
        self, client, manager_user, other_user, book_club, manager_membership, other_membership
    ):
        """Test that a manager cannot remove members."""
        client.force_login(manager_user)
        url = reverse("remove_member", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.delete(url)
        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_manager_cannot_edit_club_settings(self, client, manager_user, book_club, manager_membership):
        """Test that a manager cannot edit club settings (POST to config)."""
        client.force_login(manager_user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"name": "Hacked Name"})
        # Should redirect with error message since they can't manage settings
        assert response.status_code == HTTPStatus.FOUND

    def test_manager_is_manager_property(self, manager_membership):
        """Test that is_manager property returns True for managers."""
        assert manager_membership.is_manager is True
        assert manager_membership.is_admin is False


# ============================================================================
# Admin Permission Tests
# ============================================================================


class TestAdminPermissions:
    """Tests that admins can manage everything."""

    def test_admin_can_view_book_club(self, client, user, book_club, membership):
        """Test that an admin can view the book club."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_admin_can_create_poll(self, client, user, book_club, membership):
        """Test that an admin can create a poll."""
        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_admin_can_create_meeting_proposal(self, client, user, book_club, membership):
        """Test that an admin can create a meeting proposal."""
        client.force_login(user)
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_admin_can_set_current_book(self, client, user, book_club, book, membership):
        """Test that an admin can set the current book."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.patch(
            url,
            data=json.dumps({"current_book": str(book.id)}),
            content_type="application/json",
        )
        assert response.status_code == HTTPStatus.OK
        book_club.refresh_from_db()
        assert book_club.current_book == book

    def test_admin_can_add_member(self, client, user, third_user, book_club, membership):
        """Test that an admin can add other members."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"username": third_user.username})
        # Should succeed (OK or redirect to same page)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)
        # Verify member was added
        assert BookClubMembership.objects.filter(user=third_user, book_club=book_club).exists()

    def test_admin_can_remove_member(self, client, user, other_user, book_club, membership, other_membership):  # noqa: PLR0913
        """Test that an admin can remove members."""
        client.force_login(user)
        url = reverse("remove_member", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.delete(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)
        # Verify member was removed
        assert not BookClubMembership.objects.filter(id=other_membership.id).exists()

    def test_admin_can_access_config(self, client, user, book_club, membership):
        """Test that an admin can access and edit club config."""
        client.force_login(user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_admin_is_admin_property(self, membership):
        """Test that is_admin property returns True for admins."""
        assert membership.is_admin is True
        assert membership.is_manager is False


# ============================================================================
# Superuser Bypass Prevention Tests
# ============================================================================


class TestSuperuserBypassPrevention:
    """Tests that superusers are still restricted by their role in the book club.

    This is critical because Django's has_perm() returns True for all permissions
    when the user is a superuser. We use role-based checks to prevent this.
    """

    def test_superuser_manager_cannot_add_member(
        self, client, superuser_manager, third_user, book_club, superuser_manager_membership
    ):
        """Test that a superuser with manager role cannot add members."""
        client.force_login(superuser_manager)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"username": third_user.username})
        # Should be forbidden even though user is superuser
        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_superuser_manager_cannot_remove_member(  # noqa: PLR0913
        self, client, superuser_manager, other_user, book_club, superuser_manager_membership, other_membership
    ):
        """Test that a superuser with manager role cannot remove members."""
        client.force_login(superuser_manager)
        url = reverse("remove_member", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.delete(url)
        # Should be forbidden even though user is superuser
        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_superuser_manager_cannot_edit_club_settings(
        self, client, superuser_manager, book_club, superuser_manager_membership
    ):
        """Test that a superuser with manager role cannot edit club settings."""
        client.force_login(superuser_manager)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"name": "Hacked Name"})
        # Should redirect with error message
        assert response.status_code == HTTPStatus.FOUND

    def test_superuser_manager_can_create_poll(
        self, client, superuser_manager, book_club, superuser_manager_membership
    ):
        """Test that a superuser with manager role CAN create polls (manager permission)."""
        client.force_login(superuser_manager)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_superuser_member_cannot_create_poll(
        self, client, superuser_member, book_club, superuser_member_membership
    ):
        """Test that a superuser with only member role cannot create polls."""
        client.force_login(superuser_member)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        # Should be forbidden even though user is superuser
        assert response.status_code in (HTTPStatus.FORBIDDEN, HTTPStatus.FOUND)

    def test_superuser_member_cannot_create_meeting_proposal(
        self, client, superuser_member, book_club, superuser_member_membership
    ):
        """Test that a superuser with only member role cannot create meeting proposals."""
        client.force_login(superuser_member)
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        # Should be forbidden even though user is superuser
        assert response.status_code in (HTTPStatus.FORBIDDEN, HTTPStatus.FOUND)

    def test_superuser_member_cannot_set_current_book(
        self, client, superuser_member, book_club, book, superuser_member_membership
    ):
        """Test that a superuser with only member role cannot set current book."""
        client.force_login(superuser_member)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.patch(
            url,
            data=json.dumps({"current_book": str(book.id)}),
            content_type="application/json",
        )
        # Should get error message about lack of permission
        assert response.status_code == HTTPStatus.OK
        assert b"permission" in response.content.lower() or b"don&#x27;t have" in response.content


# ============================================================================
# Role Transition Tests
# ============================================================================


class TestRoleTransitions:
    """Tests for role transition methods."""

    def test_promote_member_to_manager(self, user, other_user, book_club, other_membership):
        """Test promoting a member to manager."""
        assert other_membership.is_admin is False
        assert other_membership.is_manager is False

        other_membership.make_manager(changed_by_user=user)
        other_membership.refresh_from_db()

        assert other_membership.is_manager is True
        assert other_membership.is_admin is False

    def test_promote_member_to_admin(self, user, other_user, book_club, other_membership):
        """Test promoting a member directly to admin."""
        assert other_membership.is_admin is False

        other_membership.make_admin(changed_by_user=user)
        other_membership.refresh_from_db()

        assert other_membership.is_admin is True
        assert other_membership.is_manager is False

    def test_promote_manager_to_admin(self, user, manager_user, book_club, manager_membership):
        """Test promoting a manager to admin."""
        assert manager_membership.is_manager is True
        assert manager_membership.is_admin is False

        manager_membership.make_admin(changed_by_user=user)
        manager_membership.refresh_from_db()

        assert manager_membership.is_admin is True
        assert manager_membership.is_manager is False

    def test_demote_admin_to_manager(self, user, other_user, book_club, other_membership):
        """Test demoting an admin to manager."""
        # First make them admin
        other_membership.make_admin(changed_by_user=user)
        other_membership.refresh_from_db()
        assert other_membership.is_admin is True

        # Demote to manager
        other_membership.make_manager(changed_by_user=user)
        other_membership.refresh_from_db()

        assert other_membership.is_manager is True
        assert other_membership.is_admin is False

    def test_demote_admin_to_member(self, user, other_user, book_club, other_membership):
        """Test demoting an admin to regular member."""
        # First make them admin
        other_membership.make_admin(changed_by_user=user)
        other_membership.refresh_from_db()
        assert other_membership.is_admin is True

        # Demote to member
        other_membership.demote_to_member(changed_by_user=user)
        other_membership.refresh_from_db()

        assert other_membership.is_admin is False
        assert other_membership.is_manager is False

    def test_demote_manager_to_member(self, user, manager_user, book_club, manager_membership):
        """Test demoting a manager to regular member."""
        assert manager_membership.is_manager is True

        manager_membership.demote_to_member(changed_by_user=user)
        manager_membership.refresh_from_db()

        assert manager_membership.is_manager is False
        assert manager_membership.is_admin is False
