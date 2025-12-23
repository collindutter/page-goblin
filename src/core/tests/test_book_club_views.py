"""Smoke tests for book club views."""

import json
from http import HTTPStatus

import pytest
from django.urls import reverse

# ============================================================================
# Core Book Club Operations
# ============================================================================


@pytest.mark.smoke
class TestBookClubCreateView:
    """Tests for book_club_create_view."""

    def test_unauthenticated(self, client):
        """Test create view redirects unauthenticated users to login."""
        response = client.get(reverse("book_club_create"))
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_authenticated(self, client, user):
        """Test authenticated user can view create form."""
        client.force_login(user)
        response = client.get(reverse("book_club_create"))
        assert response.status_code == HTTPStatus.OK

    def test_post_authenticated(self, client, user):
        """Test authenticated user can submit create form."""
        client.force_login(user)
        response = client.post(reverse("book_club_create"), data={"name": "New Book Club"})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


@pytest.mark.smoke
class TestBookClubDetailView:
    """Tests for book_club_detail_view."""

    def test_unauthenticated(self, client, book_club):
        """Test detail view redirects unauthenticated users to login."""
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club):
        """Test member can view book club detail page."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club):
        """Test non-member gets 403 Forbidden or 302 redirect."""
        client.force_login(other_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)

    def test_post_admin(self, client, user, book_club):
        """Test admin can POST to book club detail."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"username": "newuser"})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_patch_admin(self, client, user, book_club, book):
        """Test admin can PATCH book club detail."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.patch(
            url,
            data=json.dumps({"current_book": str(book.id)}),
            content_type="application/json",
        )
        assert response.status_code == HTTPStatus.OK


@pytest.mark.smoke
class TestJoinBookClubView:
    """Tests for join_book_club_view."""

    def test_unauthenticated(self, client):
        """Test join view redirects unauthenticated users to login."""
        response = client.post(reverse("book_club_join"), data={"shortcode": "ABC123"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_authenticated(self, client, other_user, book_club):
        """Test authenticated user can submit join form."""
        client.force_login(other_user)
        response = client.post(reverse("book_club_join"), data={"shortcode": book_club.shortcode})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


@pytest.mark.smoke
class TestJoinBookClubLinkView:
    """Tests for join_book_club_link_view."""

    def test_unauthenticated(self, client, book_club):
        """Test join link view works for unauthenticated users."""
        url = reverse("book_club_join_link", kwargs={"shortcode": book_club.shortcode})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_authenticated(self, client, other_user, book_club):
        """Test join link view works for authenticated users."""
        client.force_login(other_user)
        url = reverse("book_club_join_link", kwargs={"shortcode": book_club.shortcode})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


@pytest.mark.smoke
class TestLeaveBookClubView:
    """Tests for leave_book_club_view."""

    def test_unauthenticated(self, client, book_club):
        """Test leave view redirects unauthenticated users to login."""
        url = reverse("leave_book_club", kwargs={"book_club_id": book_club.id})
        response = client.delete(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_delete_non_admin_member(self, client, other_user, book_club, other_membership):
        """Test non-admin member can leave book club."""
        client.force_login(other_user)
        url = reverse("leave_book_club", kwargs={"book_club_id": book_club.id})
        response = client.delete(url)
        assert response.status_code in (200, 302, 403)


# ============================================================================
# Member Management
# ============================================================================


@pytest.mark.smoke
class TestBookClubMembersView:
    """Tests for book_club_members_view."""

    def test_unauthenticated(self, client, book_club):
        """Test members view redirects unauthenticated users to login."""
        url = reverse("book_club_members", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club):
        """Test member can view members page."""
        client.force_login(user)
        url = reverse("book_club_members", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club):
        """Test non-member gets 403 Forbidden or 302 redirect."""
        client.force_login(other_user)
        url = reverse("book_club_members", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestGrantAdminView:
    """Tests for grant_admin_view."""

    def test_unauthenticated(self, client, book_club, other_membership):
        """Test grant admin view redirects unauthenticated users to login."""
        url = reverse("grant_admin", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.patch(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_patch_admin(self, client, user, book_club, other_membership):
        """Test admin can grant admin rights."""
        client.force_login(user)
        url = reverse("grant_admin", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_patch_non_admin(self, client, other_user, book_club, membership):
        """Test non-admin cannot grant admin rights."""
        client.force_login(other_user)
        url = reverse("grant_admin", kwargs={"book_club_id": book_club.id, "membership_id": membership.id})
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestRemoveAdminView:
    """Tests for remove_admin_view."""

    def test_unauthenticated(self, client, book_club, membership):
        """Test remove admin view redirects unauthenticated users to login."""
        url = reverse("remove_admin", kwargs={"book_club_id": book_club.id, "membership_id": membership.id})
        response = client.patch(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_patch_admin(self, client, user, book_club, other_membership):
        """Test admin can remove admin rights."""
        client.force_login(user)
        url = reverse("remove_admin", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_patch_non_admin(self, client, other_user, book_club, membership):
        """Test non-admin cannot remove admin rights."""
        client.force_login(other_user)
        url = reverse("remove_admin", kwargs={"book_club_id": book_club.id, "membership_id": membership.id})
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestUpdateMemberStatusView:
    """Tests for update_member_status_view."""

    def test_unauthenticated(self, client, book_club, other_membership):
        """Test update status view redirects unauthenticated users to login."""
        url = reverse(
            "update_member_status", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id}
        )
        response = client.post(url, data={"status": "good_standing"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, other_membership):
        """Test admin can update member status."""
        client.force_login(user)
        url = reverse(
            "update_member_status", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id}
        )
        response = client.post(url, data={"status": "good_standing"})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_post_non_admin(self, client, other_user, book_club, membership):
        """Test non-admin cannot update member status."""
        client.force_login(other_user)
        url = reverse("update_member_status", kwargs={"book_club_id": book_club.id, "membership_id": membership.id})
        response = client.post(url, data={"status": "good_standing"})
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestRemoveMemberView:
    """Tests for remove_member_view."""

    def test_unauthenticated(self, client, book_club, other_membership):
        """Test remove member view redirects unauthenticated users to login."""
        url = reverse("remove_member", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.delete(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_delete_admin(self, client, user, book_club, other_membership):
        """Test admin can remove a member."""
        client.force_login(user)
        url = reverse("remove_member", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id})
        response = client.delete(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_delete_non_admin(self, client, other_user, book_club, membership):
        """Test non-admin cannot remove a member."""
        client.force_login(other_user)
        url = reverse("remove_member", kwargs={"book_club_id": book_club.id, "membership_id": membership.id})
        response = client.delete(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


# ============================================================================
# Book Management
# ============================================================================


@pytest.mark.smoke
class TestBookClubBooksListView:
    """Tests for book_club_books_list_view."""

    def test_unauthenticated(self, client, book_club):
        """Test books list view redirects unauthenticated users to login."""
        url = reverse("book_club_books_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club):
        """Test member can view books list."""
        client.force_login(user)
        url = reverse("book_club_books_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club):
        """Test non-member gets 403 Forbidden or 302 redirect."""
        client.force_login(other_user)
        url = reverse("book_club_books_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestBookAddView:
    """Tests for book_add_view."""

    def test_unauthenticated(self, client, book_club):
        """Test add book view redirects unauthenticated users to login."""
        url = reverse("book_add", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_admin(self, client, user, book_club):
        """Test admin can view add book form."""
        client.force_login(user)
        url = reverse("book_add", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_admin(self, client, other_user, book_club, other_membership):
        """Test non-admin gets 403 Forbidden or 302 redirect."""
        client.force_login(other_user)
        url = reverse("book_add", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)

    def test_post_admin(self, client, user, book_club):
        """Test admin can submit add book form."""
        client.force_login(user)
        url = reverse("book_add", kwargs={"book_club_id": book_club.id})
        response = client.post(
            url,
            data={
                "title": "New Book",
                "author": "New Author",
                "url": "https://example.com/newbook",
            },
        )
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


@pytest.mark.smoke
class TestBookDetailView:
    """Tests for book_detail_view."""

    def test_unauthenticated(self, client, book_club, book):
        """Test book detail view redirects unauthenticated users to login."""
        url = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club, book):
        """Test member can view book detail."""
        client.force_login(user)
        url = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club, book):
        """Test non-member gets 403 Forbidden or 302 redirect."""
        client.force_login(other_user)
        url = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


# ============================================================================
# Book Rating
# ============================================================================


@pytest.mark.smoke
class TestUpdateCurrentBookStatusView:
    """Tests for update_current_book_status_view."""

    def test_unauthenticated_patch(self, client, book_club):
        """Test update current book redirects unauthenticated users to login."""
        url = reverse("current_book_rating", kwargs={"book_club_id": book_club.id})
        response = client.patch(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_patch_member(self, client, user, book_club):
        """Test member can PATCH current book status."""
        client.force_login(user)
        url = reverse("current_book_rating", kwargs={"book_club_id": book_club.id})
        response = client.patch(url, data=json.dumps({"status": "in_progress"}), content_type="application/json")
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.BAD_REQUEST)

    def test_delete_member(self, client, user, book_club):
        """Test member can DELETE current book rating."""
        client.force_login(user)
        url = reverse("current_book_rating", kwargs={"book_club_id": book_club.id})
        response = client.delete(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.BAD_REQUEST)


@pytest.mark.smoke
class TestRateBookView:
    """Tests for rate_book_view."""

    def test_unauthenticated(self, client, book_club, meeting):
        """Test rate book view redirects unauthenticated users to login."""
        url = reverse("rate_book", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})
        response = client.post(url, data={"rating": "5"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_member(self, client, user, book_club, meeting):
        """Test member can rate a book."""
        client.force_login(user)
        url = reverse("rate_book", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})
        response = client.post(url, data={"rating": "5"})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


@pytest.mark.smoke
class TestMarkDidNotReadView:
    """Tests for mark_did_not_read_view."""

    def test_unauthenticated(self, client, book_club, meeting):
        """Test mark did not read view redirects unauthenticated users to login."""
        url = reverse("mark_did_not_read", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})
        response = client.post(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_member(self, client, user, book_club, meeting):
        """Test member can mark book as not read."""
        client.force_login(user)
        url = reverse("mark_did_not_read", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


# ============================================================================
# Configuration & Admin
# ============================================================================


@pytest.mark.smoke
class TestBookClubConfigView:
    """Tests for book_club_config_view."""

    def test_unauthenticated(self, client, book_club):
        """Test config view redirects unauthenticated users to login."""
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_admin(self, client, user, book_club):
        """Test admin can view config page."""
        client.force_login(user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_admin(self, client, other_user, book_club, other_membership):
        """Test non-admin gets 403 Forbidden or 302 redirect."""
        client.force_login(other_user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)

    def test_post_admin(self, client, user, book_club):
        """Test admin can submit config form."""
        client.force_login(user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.post(url, data={"voting_permission": "all"})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


# ============================================================================
# Rotation Management
# ============================================================================


@pytest.mark.smoke
class TestRotationResetView:
    """Tests for rotation_reset_view."""

    def test_unauthenticated(self, client, book_club):
        """Test rotation reset view redirects unauthenticated users to login."""
        url = reverse("rotation_reset", kwargs={"book_club_id": book_club.id})
        response = client.post(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, book_club_config):
        """Test admin can reset rotation."""
        client.force_login(user)
        url = reverse("rotation_reset", kwargs={"book_club_id": book_club.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_post_non_admin(self, client, other_user, book_club, other_membership):
        """Test non-admin cannot reset rotation."""
        client.force_login(other_user)
        url = reverse("rotation_reset", kwargs={"book_club_id": book_club.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestRotationRemoveMemberView:
    """Tests for rotation_remove_member_view."""

    def test_unauthenticated(self, client, book_club, membership):
        """Test rotation remove member view redirects unauthenticated users to login."""
        url = reverse("rotation_remove_member", kwargs={"book_club_id": book_club.id, "membership_id": membership.id})
        response = client.post(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, other_membership):
        """Test admin can remove member from rotation."""
        client.force_login(user)
        url = reverse(
            "rotation_remove_member", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id}
        )
        response = client.post(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_post_non_admin(self, client, other_user, book_club, membership):
        """Test non-admin cannot remove member from rotation."""
        client.force_login(other_user)
        url = reverse("rotation_remove_member", kwargs={"book_club_id": book_club.id, "membership_id": membership.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestRotationMembershipUpdateView:
    """Tests for rotation_membership_update_view."""

    def test_unauthenticated(self, client, book_club, membership):
        """Test rotation update view redirects unauthenticated users to login."""
        url = reverse(
            "rotation_membership_update", kwargs={"book_club_id": book_club.id, "membership_id": membership.id}
        )
        response = client.patch(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_patch_admin(self, client, user, book_club, other_membership):
        """Test admin can update rotation membership."""
        client.force_login(user)
        url = reverse(
            "rotation_membership_update", kwargs={"book_club_id": book_club.id, "membership_id": other_membership.id}
        )
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_patch_non_admin(self, client, other_user, book_club, membership):
        """Test non-admin cannot update rotation membership."""
        client.force_login(other_user)
        url = reverse(
            "rotation_membership_update", kwargs={"book_club_id": book_club.id, "membership_id": membership.id}
        )
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


# ============================================================================
# Activity
# ============================================================================


@pytest.mark.smoke
class TestActivityListView:
    """Tests for activity_list_view."""

    def test_unauthenticated(self, client, book_club):
        """Test activity list view redirects unauthenticated users to login."""
        url = reverse("activity_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club):
        """Test member can view activity list."""
        client.force_login(user)
        url = reverse("activity_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club):
        """Test non-member gets 403 Forbidden or 302 redirect."""
        client.force_login(other_user)
        url = reverse("activity_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)
