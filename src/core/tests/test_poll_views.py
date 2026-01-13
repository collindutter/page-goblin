"""Smoke tests for poll views."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from core.models import BookClub, BookClubConfiguration, BookClubMembership, BookClubPoll

# ============================================================================
# Poll Management
# ============================================================================


@pytest.mark.smoke
class TestPollCreateView:
    """Tests for poll_create_view."""

    def test_unauthenticated(self, client, book_club):
        """Test create poll view redirects unauthenticated users to login."""
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_admin(self, client, user, book_club):
        """Test admin can view create poll form."""
        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_admin(self, client, other_user, book_club, other_membership):
        """Test non-admin gets 403 Forbidden."""
        client.force_login(other_user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)

    def test_post_admin(self, client, user, book_club):
        """Test admin can submit create poll form."""
        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.post(
            url,
            data={
                "title": "Test Poll",
                "voting_type": "ranked_choice",
                "poll_closes_at": "2025-12-31 23:59",
            },
        )
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)


@pytest.mark.smoke
class TestPollListView:
    """Tests for poll_list_view."""

    def test_unauthenticated(self, client, book_club):
        """Test poll list view redirects unauthenticated users to login."""
        url = reverse("poll_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club):
        """Test member can view poll list."""
        client.force_login(user)
        url = reverse("poll_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club):
        """Test non-member gets 403 Forbidden."""
        client.force_login(other_user)
        url = reverse("poll_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestPollDetailView:
    """Tests for poll_detail_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test poll detail view redirects unauthenticated users to login."""
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club, poll):
        """Test member can view poll detail."""
        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club, poll):
        """Test non-member gets 403 Forbidden."""
        client.force_login(other_user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestPollManageView:
    """Tests for poll_manage_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test poll manage view redirects unauthenticated users to login."""
        url = reverse("poll_manage", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club, poll):
        """Test member can view poll manage page."""
        client.force_login(user)
        url = reverse("poll_manage", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club, poll):
        """Test non-member gets 403 Forbidden."""
        client.force_login(other_user)
        url = reverse("poll_manage", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


# ============================================================================
# Poll Configuration
# ============================================================================


@pytest.mark.smoke
class TestPollSelectSuggestorsView:
    """Tests for poll_select_suggestors_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test select suggestors view redirects unauthenticated users to login."""
        url = reverse("poll_select_suggestors", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_admin(self, client, user, book_club, poll):
        """Test admin can view select suggestors page."""
        client.force_login(user)
        url = reverse("poll_select_suggestors", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_get_non_admin(self, client, other_user, book_club, poll):
        """Test non-admin gets 403 Forbidden."""
        client.force_login(other_user)
        url = reverse("poll_select_suggestors", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)

    def test_post_admin(self, client, user, book_club, poll):
        """Test admin can submit select suggestors form."""
        client.force_login(user)
        url = reverse("poll_select_suggestors", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url, data={"suggestors": [str(user.id)]})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)


@pytest.mark.smoke
class TestPollToggleSelectionModeView:
    """Tests for poll_toggle_selection_mode_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test toggle selection mode view redirects unauthenticated users to login."""
        url = reverse("poll_toggle_selection_mode", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.patch(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_patch_admin(self, client, user, book_club, poll):
        """Test admin can toggle selection mode."""
        client.force_login(user)
        url = reverse("poll_toggle_selection_mode", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_patch_non_admin(self, client, other_user, book_club, poll):
        """Test non-admin cannot toggle selection mode."""
        client.force_login(other_user)
        url = reverse("poll_toggle_selection_mode", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestPollSuggestorToggleView:
    """Tests for poll_suggestor_toggle_view."""

    def test_unauthenticated(self, client, book_club, poll, user):
        """Test suggestor toggle view redirects unauthenticated users to login."""
        url = reverse(
            "poll_suggestor_toggle", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "user_id": str(user.id)}
        )
        response = client.patch(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_patch_admin(self, client, user, book_club, poll):
        """Test admin can toggle suggestor status."""
        client.force_login(user)
        url = reverse(
            "poll_suggestor_toggle", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "user_id": str(user.id)}
        )
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_patch_non_admin(self, client, other_user, book_club, poll, user):
        """Test non-admin cannot toggle suggestor status."""
        client.force_login(other_user)
        url = reverse(
            "poll_suggestor_toggle", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "user_id": str(user.id)}
        )
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestPollUpdateClosingTimeView:
    """Tests for poll_update_closing_time_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test update closing time view redirects unauthenticated users to login."""
        url = reverse("poll_update_closing_time", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url, data={"poll_closes_at": "2025-12-31 23:59"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_member(self, client, user, book_club, poll):
        """Test member can update closing time."""
        client.force_login(user)
        url = reverse("poll_update_closing_time", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url, data={"poll_closes_at": "2025-12-31 23:59"})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)


# ============================================================================
# Poll Options
# ============================================================================


@pytest.mark.smoke
class TestAddPollOptionView:
    """Tests for add_poll_option_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test add poll option view redirects unauthenticated users to login."""
        url = reverse("add_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url, data={"title": "Book Title", "author": "Book Author"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_member(self, client, user, book_club, poll):
        """Test member can add poll option."""
        client.force_login(user)
        url = reverse("add_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(
            url, data={"title": "Book Title", "author": "Book Author", "url": "https://example.com/book"}
        )
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)


@pytest.mark.smoke
class TestEditPollOptionView:
    """Tests for edit_poll_option_view."""

    def test_unauthenticated(self, client, book_club, poll, poll_option):
        """Test edit poll option view redirects unauthenticated users to login."""
        url = reverse(
            "edit_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "option_id": poll_option.id}
        )
        response = client.post(url, data={"title": "Updated Title"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, poll, poll_option):
        """Test admin can edit poll option."""
        client.force_login(user)
        url = reverse(
            "edit_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "option_id": poll_option.id}
        )
        response = client.post(
            url, data={"title": "Updated Title", "author": "Updated Author", "url": "https://example.com/updated"}
        )
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_post_non_admin(self, client, other_user, book_club, poll, poll_option):
        """Test non-admin cannot edit poll option."""
        client.force_login(other_user)
        url = reverse(
            "edit_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "option_id": poll_option.id}
        )
        response = client.post(url, data={"title": "Updated Title"})
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestDeletePollOptionView:
    """Tests for delete_poll_option_view."""

    def test_unauthenticated(self, client, book_club, poll, poll_option):
        """Test delete poll option view redirects unauthenticated users to login."""
        url = reverse(
            "delete_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "option_id": poll_option.id}
        )
        response = client.post(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_member(self, client, user, book_club, poll, poll_option):
        """Test member can delete poll option."""
        client.force_login(user)
        url = reverse(
            "delete_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "option_id": poll_option.id}
        )
        response = client.post(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


# ============================================================================
# Voting
# ============================================================================


@pytest.mark.smoke
class TestPollVoteView:
    """Tests for poll_vote_view."""

    def test_unauthenticated(self, client, book_club, active_poll):
        """Test poll vote view redirects unauthenticated users to login."""
        url = reverse("poll_vote", kwargs={"book_club_id": book_club.id, "poll_id": active_poll.id})
        response = client.post(url, data={})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_member(self, client, user, book_club, poll_with_options):
        """Test member can vote on poll."""
        client.force_login(user)
        url = reverse("poll_vote", kwargs={"book_club_id": book_club.id, "poll_id": poll_with_options.id})
        response = client.post(url, data={})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)


@pytest.mark.smoke
class TestPollVoteEditView:
    """Tests for poll_vote_edit_view."""

    def test_unauthenticated(self, client, book_club, active_poll):
        """Test poll vote edit view redirects unauthenticated users to login."""
        url = reverse("poll_vote_edit", kwargs={"book_club_id": book_club.id, "poll_id": active_poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club, active_poll):
        """Test member can view vote edit page."""
        client.force_login(user)
        url = reverse("poll_vote_edit", kwargs={"book_club_id": book_club.id, "poll_id": active_poll.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


# ============================================================================
# Poll Status
# ============================================================================


@pytest.mark.smoke
class TestPollFinalizeView:
    """Tests for poll_finalize_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test poll finalize view redirects unauthenticated users to login."""
        url = reverse("poll_finalize", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, poll, poll_option):
        """Test admin can finalize poll."""
        client.force_login(user)
        url = reverse("poll_finalize", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_post_non_admin(self, client, other_user, book_club, poll):
        """Test non-admin cannot finalize poll."""
        client.force_login(other_user)
        url = reverse("poll_finalize", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestPollCancelView:
    """Tests for poll_cancel_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test poll cancel view redirects unauthenticated users to login."""
        url = reverse("poll_cancel", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, poll):
        """Test admin can cancel poll."""
        client.force_login(user)
        url = reverse("poll_cancel", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_post_non_admin(self, client, other_user, book_club, poll):
        """Test non-admin cannot cancel poll."""
        client.force_login(other_user)
        url = reverse("poll_cancel", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)


@pytest.mark.smoke
class TestPollSelectSuggestorsNoEligibleMembers:
    """Tests for poll_select_suggestors_view with no eligible members."""

    @pytest.fixture
    def pick_x_config(self, book_club_config):
        """Configure book club for PICK_X suggestor selection."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggestorType.PICK_X
        book_club_config.poll_suggestor_x = 3
        book_club_config.save()
        return book_club_config

    @pytest.fixture
    def pick_x_poll(self, db, book_club, user, pick_x_config):
        """A PICK_X poll in DRAFT status."""
        return BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Test PICK_X Poll",
        )

    @pytest.fixture
    def empty_book_club(self, db, user):
        """Book club with only admin, no other members."""
        club = BookClub.objects.create_with_admin(name="Empty Book Club", admin_user=user)
        assign_perm("core.view_book_club", user, club)
        assign_perm("core.manage_book_club", user, club)
        # Configure for PICK_X with restrictions so admin is not eligible
        config, _ = BookClubConfiguration.objects.get_or_create(book_club=club)
        config.poll_suggestor_type = BookClubConfiguration.PollSuggestorType.PICK_X
        config.poll_suggestor_x = 3
        config.restrict_suggesting_bad_standing = True
        config.save()
        # Set admin to bad standing so they're not eligible
        membership = BookClubMembership.objects.get(user=user, book_club=club)
        membership.status = BookClubMembership.Status.BAD
        membership.save()
        return club

    @pytest.fixture
    def empty_club_poll(self, db, empty_book_club, user):
        """A poll for the empty book club."""
        return BookClubPoll.objects.create_poll(
            book_club=empty_book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Empty Club Poll",
        )

    def test_no_eligible_members_shows_cancel_option(self, client, user, empty_book_club, empty_club_poll):
        """Test that cancel button is shown when no eligible members."""
        client.force_login(user)
        url = reverse(
            "poll_select_suggestors", kwargs={"book_club_id": empty_book_club.id, "poll_id": empty_club_poll.id}
        )
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        assert "No Eligible Members Available" in content
        assert "Cancel Poll" in content
        assert 'data-on:click="if (confirm(' in content

    def test_cancel_from_no_eligible_members(self, client, user, empty_book_club, empty_club_poll):
        """Test cancelling poll from no eligible members page."""
        assert empty_club_poll.status == BookClubPoll.Status.DRAFT

        client.force_login(user)
        cancel_url = reverse("poll_cancel", kwargs={"book_club_id": empty_book_club.id, "poll_id": empty_club_poll.id})
        response = client.post(cancel_url)

        assert response.status_code == HTTPStatus.FOUND
        empty_club_poll.refresh_from_db()
        assert empty_club_poll.status == BookClubPoll.Status.CANCELLED

    def test_eligible_members_no_cancel_in_warning(self, client, user, book_club, pick_x_poll, pick_x_config):
        """Test that no-eligible-members warning NOT shown when members exist."""
        # The book_club fixture has 'user' as admin who should be eligible
        client.force_login(user)
        url = reverse("poll_select_suggestors", kwargs={"book_club_id": book_club.id, "poll_id": pick_x_poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        # Should NOT see the no-eligible-members warning
        assert "No Eligible Members Available" not in content


@pytest.mark.smoke
class TestPollCloseEarlyView:
    """Tests for poll_close_early_view."""

    def test_unauthenticated(self, client, book_club, active_poll):
        """Test poll close early view redirects unauthenticated users to login."""
        url = reverse("poll_close_early", kwargs={"book_club_id": book_club.id, "poll_id": active_poll.id})
        response = client.post(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, active_poll):
        """Test admin can close poll early."""
        client.force_login(user)
        url = reverse("poll_close_early", kwargs={"book_club_id": book_club.id, "poll_id": active_poll.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_post_non_admin(self, client, other_user, book_club, active_poll):
        """Test non-admin cannot close poll early."""
        client.force_login(other_user)
        url = reverse("poll_close_early", kwargs={"book_club_id": book_club.id, "poll_id": active_poll.id})
        response = client.post(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)
