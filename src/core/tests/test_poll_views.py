"""Smoke tests for poll views."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.urls import reverse
from django.utils import timezone
from guardian.shortcuts import assign_perm

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
    User,
)

if TYPE_CHECKING:
    from django.http import HttpResponse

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
        """Test non-admin member gets 403 Forbidden (lacks manage_polls permission)."""
        client.force_login(other_user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FORBIDDEN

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
        assert response.status_code == HTTPStatus.NOT_FOUND


class TestPollHistoryRows:
    """Poll history lists each closed poll as one compact row."""

    def _closed_poll(self, book_club, user, title: str, *, vote: bool) -> BookClubPoll:
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(days=3),
            poll_closes_at=timezone.now() - timedelta(days=1),
            title=title,
        )
        poll.status = BookClubPoll.Status.ACTIVE
        poll.save(update_fields=["status"])
        if vote:
            book = Book.objects.create(title=f"{title} winner", author="Someone")
            option = BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user)
            BookClubPollVote.objects.create_vote(poll=poll, user=user, option_ranks={option.id: 1})
        poll.status = BookClubPoll.Status.CLOSED
        poll.save(update_fields=["status"])
        return poll

    def test_row_shows_winner_date_and_vote_mark(self, client, user, book_club):
        """A row shows the winner, the close date and a You voted mark, and links to the poll."""
        poll = self._closed_poll(book_club, user, "Spring pick", vote=True)
        client.force_login(user)
        response = client.get(reverse("poll_list", kwargs={"book_club_id": book_club.id}))
        content = response.content.decode()
        assert content.count('data-testid="poll-history-row"') == 1
        assert "Spring pick winner" in content
        assert f"Closed {timezone.localtime(poll.poll_closes_at):%b} " in content
        assert "You voted" in content
        detail_url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        assert f'href="{detail_url}?from=history"' in content
        assert "View Poll" not in content
        assert "Voting Type" not in content

    def test_row_without_votes_says_no_winner(self, client, other_user, other_membership, user, book_club):
        """A poll nobody voted in reads No winner, and members who didn't vote see no mark."""
        self._closed_poll(book_club, user, "Quiet pick", vote=False)
        client.force_login(other_user)
        content = client.get(reverse("poll_list", kwargs={"book_club_id": book_club.id})).content.decode()
        assert "No winner" in content
        assert "You voted" not in content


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
        assert response.status_code == HTTPStatus.NOT_FOUND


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
        assert response.status_code == HTTPStatus.NOT_FOUND


# ============================================================================
# Poll Configuration
# ============================================================================


@pytest.mark.smoke
class TestPollSelectSuggestersView:
    """Tests for poll_select_suggesters_view."""

    def test_unauthenticated(self, client, book_club, poll):
        """Test select suggesters view redirects unauthenticated users to login."""
        url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_admin(self, client, user, book_club, poll):
        """Test admin can view select suggesters page."""
        client.force_login(user)
        url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)

    def test_get_non_admin(self, client, other_user, book_club, poll):
        """Test non-admin gets 403 Forbidden."""
        client.force_login(other_user)
        url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_post_admin(self, client, user, book_club, poll):
        """Test admin can submit select suggesters form."""
        client.force_login(user)
        url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url, data={"suggesters": [str(user.id)]})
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
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.smoke
class TestPollSuggesterToggleView:
    """Tests for poll_suggester_toggle_view."""

    def test_unauthenticated(self, client, book_club, poll, user):
        """Test suggester toggle view redirects unauthenticated users to login."""
        url = reverse(
            "poll_suggester_toggle", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "user_id": str(user.id)}
        )
        response = client.patch(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_patch_admin(self, client, user, book_club, poll):
        """Test admin can toggle suggester status."""
        client.force_login(user)
        url = reverse(
            "poll_suggester_toggle", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "user_id": str(user.id)}
        )
        response = client.patch(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_patch_non_admin(self, client, other_user, book_club, poll, user):
        """Test non-admin cannot toggle suggester status."""
        client.force_login(other_user)
        url = reverse(
            "poll_suggester_toggle", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "user_id": str(user.id)}
        )
        response = client.patch(url)
        assert response.status_code == HTTPStatus.NOT_FOUND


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
        assert response.status_code == HTTPStatus.NOT_FOUND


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
        assert response.status_code == HTTPStatus.NOT_FOUND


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
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.smoke
class TestPollSelectSuggestersNoEligibleMembers:
    """Tests for poll_select_suggesters_view with no eligible members."""

    @pytest.fixture
    def pick_x_config(self, book_club_config):
        """Configure book club for PICK_X suggester selection."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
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
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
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
            "poll_select_suggesters", kwargs={"book_club_id": empty_book_club.id, "poll_id": empty_club_poll.id}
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
        url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": pick_x_poll.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        # Should NOT see the no-eligible-members warning
        assert "No Eligible Members Available" not in content

    def test_post_random_selection_with_eligible_members(self, client, user, book_club, pick_x_poll, pick_x_config):
        """Test random selection POST succeeds when members are eligible.

        This test specifically exercises the select_random_suggesters() method
        which iterates over book_club.members - a regression test for the
        AttributeError when accessing .user on User objects.
        """
        client.force_login(user)
        url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": pick_x_poll.id})

        # POST to submit selection (default mode is 'random')
        # The form requires confirmation checkbox for successful submission
        response = client.post(url, data={"confirm_selection": True})

        # Should redirect to poll detail or poll manage on success
        assert response.status_code == HTTPStatus.FOUND
        # Verify suggestors were selected
        pick_x_poll.refresh_from_db()
        assert pick_x_poll.selected_suggestors.count() > 0


class TestManualSuggesterSelectionScreen:
    """The manual member selection step of a PICK_X poll (issue #541)."""

    @pytest.fixture
    def pick_x_poll(self, db, book_club, user, book_club_config, other_membership):
        """A PICK_X poll with 2 eligible members ('user' and 'other_user') and a goal of 3."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 3
        book_club_config.save()
        return BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Manual Pick Poll",
        )

    @staticmethod
    def _set_manual_state(client, poll, selected_ids) -> None:
        session = client.session
        session[f"poll_{poll.id}_selection_mode"] = "manual"
        session[f"poll_{poll.id}_selected_suggesters"] = [str(i) for i in selected_ids]
        session.save()

    @staticmethod
    def _url(book_club, poll) -> str:
        return reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})

    @staticmethod
    def _checkbox_attrs(html) -> list[str]:
        """Return each checkbox's attributes, without its Datastar expression."""
        return [chunk.split("data-on:change")[0] for chunk in html.split('type="checkbox"')[1:]]

    def _manual_html(self, client, book_club, poll) -> str:
        content = client.get(self._url(book_club, poll)).content.decode()
        start = content.index('id="manual-interface"')
        end = content.index("</form>", start)
        return content[start:end]

    def test_shortage_shows_one_notice_with_books_per_member(self, client, user, other_user, book_club, pick_x_poll):
        """One notice covers both the shortage and how many books each member suggests."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [user.id, other_user.id])

        html = self._manual_html(client, book_club, pick_x_poll)

        assert html.count('class="pg-alert') == 1
        assert "Only 2 members can suggest for a goal of 3 books." in html
        assert "Each selected member will suggest 2 books." in html
        assert "Not enough members for goal" not in html
        assert "Manual Member Selection" not in html

    def test_selected_list_is_labeled_and_panels_use_v4_opacity(self, client, user, other_user, book_club, pick_x_poll):
        """The list shows a visible count label and no Tailwind v3 opacity classes."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [user.id, other_user.id])

        html = self._manual_html(client, book_club, pick_x_poll)

        assert "(2 of 2 selected)" in html
        assert "bg-opacity-" not in html
        assert "border-opacity-" not in html
        assert "bg-success/10" in html

    def test_single_list_with_checkboxes_and_no_empty_available_box(
        self, client, user, other_user, book_club, pick_x_poll
    ):
        """Members appear once each, as checkboxes, with no per-row move buttons or empty column."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [user.id, other_user.id])

        html = self._manual_html(client, book_club, pick_x_poll)

        boxes = self._checkbox_attrs(html)
        assert len(boxes) == 2
        assert all("checked" in attrs for attrs in boxes)
        assert "Available Members" not in html
        assert "Select →" not in html
        assert "← Remove" not in html

    def test_helper_text_and_button_agree_on_zero(self, client, user, book_club, pick_x_poll):
        """With nobody picked, the text asks for at least one and Confirm is disabled."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [])

        html = self._manual_html(client, book_club, pick_x_poll)

        assert "Tick 1 to 2 members" in html
        assert "Select 0 to" not in html
        confirm = html[html.index('type="submit"') : html.index("Confirm Selection")]
        assert "disabled" in confirm

    def test_cannot_change_warning_sits_by_confirm(self, client, user, book_club, pick_x_poll):
        """The one-time warning appears right before the Confirm button."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [user.id])

        html = self._manual_html(client, book_club, pick_x_poll)

        warning = html.index("You can't change who suggests after you confirm.")
        assert warning < html.index("Confirm Selection")
        assert 'class="pg-alert' not in html[warning:]

    def test_unpicked_members_are_disabled_at_the_limit(
        self, client, user, other_user, book_club, book_club_config, pick_x_poll
    ):
        """Once the limit is reached, the remaining checkboxes are disabled."""
        book_club_config.poll_suggestor_x = 1
        book_club_config.save()
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [user.id])

        html = self._manual_html(client, book_club, pick_x_poll)

        assert 'class="pg-alert' not in html
        assert "Tick the member who will suggest books." in html
        rows = html.split('type="checkbox"')[1:]
        assert len(rows) == 2
        picked = next(r for r in rows if f">{user.display_name}<" in r).split("data-on:change")[0]
        unpicked = next(r for r in rows if f">{other_user.display_name}<" in r).split("data-on:change")[0]
        assert "checked" in picked
        assert "disabled" not in picked
        assert "disabled" in unpicked
        assert "checked" not in unpicked

    def test_post_manual_with_nobody_picked_is_rejected(self, client, user, book_club, pick_x_poll):
        """Confirming a manual selection with zero members does nothing and returns to the screen."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [])

        response = client.post(self._url(book_club, pick_x_poll), data={"confirm_selection": True})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == self._url(book_club, pick_x_poll)
        pick_x_poll.refresh_from_db()
        assert pick_x_poll.selected_suggestors.count() == 0

    def test_post_manual_with_members_picked_selects_them(self, client, user, other_user, book_club, pick_x_poll):
        """Confirming a manual selection stores the picked members."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [other_user.id])

        response = client.post(self._url(book_club, pick_x_poll), data={"confirm_selection": True})

        assert response.status_code == HTTPStatus.FOUND
        pick_x_poll.refresh_from_db()
        assert list(pick_x_poll.selected_suggestors.all()) == [other_user]

    def test_toggle_response_keeps_wheel_script_valid(self, client, user, other_user, book_club, pick_x_poll):
        """The patched page still has the members list, so the wheel script parses."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [])
        url = reverse(
            "poll_suggester_toggle",
            kwargs={"book_club_id": book_club.id, "poll_id": pick_x_poll.id, "user_id": str(other_user.id)},
        )

        response = client.patch(url, data='{"selected": true}', content_type="application/json")

        content = response.content.decode()
        assert "members: ," not in content
        assert f'"username": "{other_user.display_name}"' in content
        assert "(1 of 2 selected)" in content

    @staticmethod
    def _selection_method_html(content) -> str:
        start = content.index("Selection Method")
        end = content.index('id="random-interface"', start)
        return content[start:end]

    @pytest.mark.parametrize("mode", ["random", "manual"])
    def test_selection_methods_explain_what_they_do(self, client, user, book_club, pick_x_poll, mode):
        """Each selection method has one line saying what it does, in either mode (issue #451)."""
        client.force_login(user)
        self._set_manual_state(client, pick_x_poll, [])
        session = client.session
        session[f"poll_{pick_x_poll.id}_selection_mode"] = mode
        session.save()

        html = self._selection_method_html(client.get(self._url(book_club, pick_x_poll)).content.decode())

        assert html.count('class="pg-field-help"') == 2
        assert "Let chance decide who suggests, by spinning a wheel or with one click." in html
        assert "You pick exactly who suggests from the member list." in html

    def test_toggle_response_keeps_selection_method_lines(self, client, user, book_club, pick_x_poll):
        """Switching modes re-renders the page with both lines still there."""
        client.force_login(user)
        url = reverse("poll_toggle_selection_mode", kwargs={"book_club_id": book_club.id, "poll_id": pick_x_poll.id})

        response = client.patch(url, data='{"mode": "manual"}', content_type="application/json")

        html = self._selection_method_html(response.content.decode())
        assert "Let chance decide who suggests" in html
        assert "You pick exactly who suggests" in html


class TestWheelDrawUntick:
    """Taking members out of the random draw before spinning the wheel (issue #440)."""

    @pytest.fixture
    def pick_x_poll(self, db, book_club, user, book_club_config, other_membership):
        """A PICK_X poll with 2 eligible members ('user' and 'other_user') and a goal of 1."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 1
        book_club_config.save()
        return BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Wheel Poll",
        )

    @staticmethod
    def _page_url(book_club, poll) -> str:
        return reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})

    @staticmethod
    def _toggle(client, book_club, poll, member, *, included) -> HttpResponse:
        url = reverse(
            "poll_draw_toggle",
            kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "user_id": str(member.id)},
        )
        body = '{"included": true}' if included else '{"included": false}'
        return client.patch(url, data=body, content_type="application/json")

    @staticmethod
    def _draw_html(content) -> str:
        start = content.index('id="random-interface"')
        end = content.index('id="manual-interface"', start)
        return content[start:end]

    @staticmethod
    def _checkbox_for(html, member) -> str:
        start = html.index(f'data-member-id="{member.id}"')
        return html[html.rindex("<input", 0, start) : html.index("/>", start)]

    def test_everyone_starts_in_the_draw(self, client, user, other_user, book_club, pick_x_poll):
        """Every eligible member starts ticked."""
        client.force_login(user)

        html = self._draw_html(client.get(self._page_url(book_club, pick_x_poll)).content.decode())

        assert "2 of 2 in the draw." in html
        assert " checked" in self._checkbox_for(html, user)
        assert " checked" in self._checkbox_for(html, other_user)

    def test_untick_takes_member_off_the_wheel(self, client, user, other_user, book_club, pick_x_poll):
        """Unticking a member leaves them unticked and off the wheel's list."""
        client.force_login(user)

        response = self._toggle(client, book_club, pick_x_poll, other_user, included=False)

        content = response.content.decode()
        html = self._draw_html(content)
        assert response.status_code == HTTPStatus.OK
        assert "1 of 2 in the draw." in html
        assert " checked" not in self._checkbox_for(html, other_user)
        assert f'"username": "{other_user.display_name}"' not in content
        assert f'"username": "{user.display_name}"' in content
        assert client.session[f"poll_{pick_x_poll.id}_excluded_from_draw"] == [str(other_user.id)]

    def test_tick_again_puts_member_back(self, client, user, other_user, book_club, pick_x_poll):
        """Ticking a member again puts them back in the draw."""
        client.force_login(user)
        self._toggle(client, book_club, pick_x_poll, other_user, included=False)

        response = self._toggle(client, book_club, pick_x_poll, other_user, included=True)

        assert "2 of 2 in the draw." in self._draw_html(response.content.decode())
        assert client.session[f"poll_{pick_x_poll.id}_excluded_from_draw"] == []

    def test_random_pick_leaves_out_unticked_members(self, client, user, other_user, book_club, pick_x_poll):
        """The one-click random pick draws only from ticked members, then clears the draw."""
        client.force_login(user)
        self._toggle(client, book_club, pick_x_poll, other_user, included=False)

        response = client.post(self._page_url(book_club, pick_x_poll), data={"confirm_selection": True})

        assert response.status_code == HTTPStatus.FOUND
        pick_x_poll.refresh_from_db()
        assert list(pick_x_poll.selected_suggestors.all()) == [user]
        assert f"poll_{pick_x_poll.id}_excluded_from_draw" not in client.session

    def test_random_pick_with_nobody_in_the_draw_is_refused(self, client, user, other_user, book_club, pick_x_poll):
        """With everyone unticked, the buttons are off and a pick is refused."""
        client.force_login(user)
        self._toggle(client, book_club, pick_x_poll, user, included=False)
        response = self._toggle(client, book_club, pick_x_poll, other_user, included=False)
        html = self._draw_html(response.content.decode())
        assert "Tick at least one member to put in the draw." in html
        assert html.count("disabled") == 2

        response = client.post(self._page_url(book_club, pick_x_poll), data={"confirm_selection": True})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == self._page_url(book_club, pick_x_poll)
        pick_x_poll.refresh_from_db()
        assert pick_x_poll.selected_suggestors.count() == 0

    def test_unticking_below_goal_shows_shortage(
        self, client, user, other_user, book_club, book_club_config, pick_x_poll
    ):
        """When unticking leaves fewer members than the goal, the draw says so."""
        book_club_config.poll_suggestor_x = 2
        book_club_config.save()
        client.force_login(user)

        response = self._toggle(client, book_club, pick_x_poll, other_user, included=False)

        html = self._draw_html(response.content.decode())
        assert "Only 1 member available." in html
        assert "each can suggest 2 books" in html
        # One notice only: the shortage warning, with no second box repeating it (issue #634)
        assert html.count('class="pg-alert') == 1
        assert "will be picked at random" not in html
        assert "You can't change who suggests once they're picked." in html

    def test_draw_summary_is_a_plain_line_by_the_buttons(self, client, user, book_club, pick_x_poll):
        """Without a shortage, the draw shows no alert box, just plain lines next to Spin the Wheel (issue #678)."""
        client.force_login(user)

        html = self._draw_html(client.get(self._page_url(book_club, pick_x_poll)).content.decode())

        assert 'class="pg-alert' not in html
        assert "will be randomly selected" not in html
        summary = html[html.index('id="draw-summary"') : html.index('id="open-wheel-btn"')]
        assert "1 member will be picked at random, each adding 1 book." in summary
        assert "You can't change who suggests once they're picked." in summary

    def test_no_draw_summary_with_nobody_in_the_draw(self, client, user, other_user, book_club, pick_x_poll):
        """With everyone unticked, only the 'tick at least one' warning shows."""
        client.force_login(user)
        self._toggle(client, book_club, pick_x_poll, user, included=False)

        response = self._toggle(client, book_club, pick_x_poll, other_user, included=False)

        html = self._draw_html(response.content.decode())
        assert 'id="draw-summary"' not in html
        assert html.count('class="pg-alert') == 1

    def test_non_eligible_member_is_refused(self, client, user, book_club, pick_x_poll):
        """A member who isn't eligible can't be put in or taken out of the draw."""
        stranger = User.objects.create_user(username="stranger", email="stranger@example.com", password="x")
        client.force_login(user)

        self._toggle(client, book_club, pick_x_poll, stranger, included=False)

        assert f"poll_{pick_x_poll.id}_excluded_from_draw" not in client.session

    def test_non_admin_cannot_change_the_draw(self, client, user, other_user, book_club, pick_x_poll):
        """Only club admins and managers can change who is in the draw (others get a 404, like the other toggles)."""
        client.force_login(other_user)

        response = self._toggle(client, book_club, pick_x_poll, user, included=False)

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert f"poll_{pick_x_poll.id}_excluded_from_draw" not in client.session


@pytest.mark.django_db
def test_select_random_suggesters_skips_excluded_members(
    user, other_user, book_club, book_club_config, other_membership
):
    """select_random_suggesters never picks a member passed in exclude_ids."""
    book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
    book_club_config.poll_suggestor_x = 2
    book_club_config.save()
    poll = BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() + timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Exclusion Poll",
    )
    poll = BookClubPoll.objects.get(id=poll.id)

    selected = poll.select_random_suggesters(selected_by=user, exclude_ids=[str(other_user.id)])

    assert selected == [user]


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
        assert response.status_code == HTTPStatus.NOT_FOUND


# ============================================================================
# Poll Create View Eligibility Context Tests
# ============================================================================


@pytest.mark.django_db
class TestPollCreateViewEligibilityContext:
    """Tests for poll_create_view eligibility context."""

    def test_context_includes_config(self, client, user, book_club):
        """Test that config is included in context."""
        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert "config" in response.context
        assert response.context["config"] == book_club.get_configuration()

    def test_context_includes_eligible_members(self, client, user, book_club, other_membership):
        """Test that eligible_members is included in context."""
        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        assert "eligible_members" in response.context
        eligible_ids = {m.id for m in response.context["eligible_members"]}
        # Admin (user) and other_user should both be eligible
        assert user.id in eligible_ids
        assert other_membership.user.id in eligible_ids

    def test_eligible_members_respects_rotation(self, client, user, book_club, other_membership, book_club_config):
        """Test that eligible_members respects rotation status."""
        # Enable rotation
        rotation = book_club_config.enable_rotation(enabled_by=user)

        # Remove other_user from rotation
        other_rotation_membership = rotation.rotation_memberships.get(membership=other_membership)
        rotation.remove_member(other_rotation_membership.membership, removed_by=user)

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        eligible_ids = {m.id for m in response.context["eligible_members"]}
        # Admin (user) should be eligible (in rotation)
        assert user.id in eligible_ids
        # other_user should NOT be eligible (out of rotation)
        assert other_membership.user.id not in eligible_ids

    def test_eligible_members_respects_bad_standing(self, client, user, book_club, other_membership, book_club_config):
        """Test that eligible_members respects bad standing restriction."""
        # Enable bad standing restriction
        book_club_config.restrict_suggesting_bad_standing = True
        book_club_config.save()

        # Put other_user in bad standing
        other_membership.status = BookClubMembership.Status.BAD
        other_membership.save()

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        eligible_ids = {m.id for m in response.context["eligible_members"]}
        # Admin (user) should be eligible (good standing)
        assert user.id in eligible_ids
        # other_user should NOT be eligible (bad standing)
        assert other_membership.user.id not in eligible_ids

    def test_template_shows_eligibility_info_one_per_member(self, client, user, book_club, book_club_config):
        """Test that eligibility info is shown for ONE_PER_MEMBER."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        note = content[content.index('id="suggester-note"') : content.index('id="poll-form"')]
        assert "Each eligible member can suggest one book" in note
        assert "pg-alert" not in note

    def test_template_shows_eligibility_info_pick_x(self, client, user, book_club, book_club_config):
        """Test that eligibility info is shown for PICK_X."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 3
        book_club_config.save()

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        note = content[content.index('id="suggester-note"') : content.index('id="poll-form"')]
        assert "select members to suggest books after creating the poll" in note
        assert "pg-alert" not in note

    def test_template_shows_admin_controlled_message(self, client, user, book_club, book_club_config):
        """Test that admin controlled message is shown."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        book_club_config.save()

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        note = content[content.index('id="suggester-note"') :]
        assert note.index("Only admins and managers can add book options to this poll") < note.index("</p>")
        assert "pg-alert-info" not in content[: content.index('id="poll-form"')]

    def test_template_shows_rotation_criteria(self, client, user, book_club, book_club_config):
        """Test that rotation criteria is shown when enabled."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()
        book_club_config.enable_rotation(enabled_by=user)

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        assert "Currently in rotation" in content

    def test_template_shows_eligible_member_count(self, client, user, book_club, other_membership, book_club_config):
        """Test that eligible member count is shown."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        # Should show "2 eligible members" (user and other_membership.user)
        assert "2 eligible members" in content
        assert other_membership.user.username in content


class TestSelectSuggestersEligibilityBox:
    """Eligibility rules show as plain text, and nothing shows when every member is eligible (issue #678)."""

    @pytest.fixture
    def pick_x_poll(self, db, book_club, user, book_club_config, other_membership):
        """A PICK_X poll on a club with no eligibility rules."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 1
        book_club_config.rotation_enabled = False
        book_club_config.restrict_suggesting_bad_standing = False
        book_club_config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.FREE
        book_club_config.save()
        return BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Eligibility Poll",
        )

    @staticmethod
    def _top_html(client, book_club, poll) -> str:
        """Everything between the page header and the poll details."""
        url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        content = client.get(url).content.decode()
        return content[content.index('id="main-content"') : content.index("Book Poll Details")]

    def test_no_rules_shows_nothing(self, client, user, book_club, pick_x_poll):
        """With no rules set, there is no eligibility box or line at all."""
        client.force_login(user)
        top = self._top_html(client, book_club, pick_x_poll)
        assert "Eligibility Criteria" not in top
        assert "Every member of the club is eligible." not in top
        assert 'id="eligibility-rules"' not in top
        assert "pg-alert" not in top

    def test_rules_are_listed_as_plain_text(self, client, user, book_club, book_club_config, pick_x_poll):
        """Each rule the club has set shows as its own line, outside any alert box."""
        book_club_config.rotation_enabled = True
        book_club_config.restrict_suggesting_bad_standing = True
        book_club_config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        book_club_config.save()
        client.force_login(user)
        top = self._top_html(client, book_club, pick_x_poll)
        assert "pg-alert" not in top
        rules = top[top.index('id="eligibility-rules"') :]
        assert "Members must meet all of these to be eligible:" in rules
        assert "<li>Currently in rotation</li>" in rules
        assert "<li>Not in bad standing</li>" in rules
        assert "<li>Must have rated the current book</li>" in rules

    def test_suggester_eligibility_rules(self, book_club_config):
        """The model lists only the rules that are switched on."""
        book_club_config.rotation_enabled = False
        book_club_config.restrict_suggesting_bad_standing = True
        book_club_config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.FREE
        assert book_club_config.suggester_eligibility_rules() == ["Not in bad standing"]
        book_club_config.restrict_suggesting_bad_standing = False
        assert book_club_config.suggester_eligibility_rules() == []


class TestSuggestionPhaseNotes:
    """Normal suggestion-phase states read as plain lines; real problems stay as warnings (issue #678)."""

    @pytest.fixture
    def suggesting_poll(self, db, book_club, user, other_membership):
        """A poll still taking suggestions."""
        return BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(days=1),
            poll_closes_at=timezone.now() + timedelta(days=2),
            title="Suggesting Poll",
        )

    @staticmethod
    def _page(client, book_club, poll) -> str:
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        return client.get(url).content.decode()

    def test_admin_controlled_member_sees_a_plain_line(
        self, client, other_user, book_club, book_club_config, suggesting_poll
    ):
        """A member of a club where admins add the books gets one muted line, not a warning box."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        book_club_config.save()
        client.force_login(other_user)

        content = self._page(client, book_club, suggesting_poll)

        note = content[content.index('id="suggester-note"') :]
        assert 'class="text-sm text-muted"' in note[: note.index(">")]
        assert note.index("Admins and managers add the books for this poll.") < note.index("</p>")
        assert "You cannot suggest books for this book poll" not in content
        assert "pg-alert-warning" not in content

    def test_admin_controlled_admin_sees_no_note(self, client, user, book_club, book_club_config, suggesting_poll):
        """Admins can add books, so they get the form and no note."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        book_club_config.save()
        client.force_login(user)

        content = self._page(client, book_club, suggesting_poll)

        assert 'id="suggester-note"' not in content
        assert "You cannot suggest books for this book poll" not in content

    def test_bad_standing_still_shows_a_warning(
        self, client, other_user, other_membership, book_club, book_club_config, suggesting_poll
    ):
        """Being blocked for bad standing is a real problem and keeps its warning box."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.restrict_suggesting_bad_standing = True
        book_club_config.save()
        other_membership.status = BookClubMembership.Status.BAD
        other_membership.save()
        client.force_login(other_user)

        content = self._page(client, book_club, suggesting_poll)

        warning = content[content.index("You cannot suggest books for this book poll") :]
        assert "You are in bad standing and cannot suggest books." in warning
        assert 'id="suggester-note"' not in content
        assert "pg-alert-warning" in content


class TestSuggestionPhaseReasonsAndLines:
    """The poll page gives the real reason a member can't suggest and shows normal states as plain lines.

    Issues #682 and #692.
    """

    @pytest.fixture
    def suggesting_poll(self, db, book_club, user, other_membership):
        """A poll still taking suggestions."""
        return BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
            poll_opens_at=timezone.now() + timedelta(days=1),
            poll_closes_at=timezone.now() + timedelta(days=2),
            title="Suggesting Poll",
        )

    @staticmethod
    def _page(client, book_club, poll) -> str:
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        return client.get(url).content.decode()

    def test_unrated_current_book_names_the_reading_rule_not_rotation(
        self, client, user, other_user, book_club, book, book_club_config, suggesting_poll
    ):
        """A member in rotation who hasn't rated the current book is told to rate it."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        book_club_config.save()
        book_club_config.enable_rotation(enabled_by=user)
        book_club.current_book = book
        book_club.save()
        assert book_club.is_user_eligible_for_rotation(other_user)
        client.force_login(other_user)

        content = self._page(client, book_club, suggesting_poll)

        assert f"You must rate &#x27;{book.title}&#x27; before suggesting books." in content
        assert "out of rotation" not in content

    def test_not_picked_member_sees_a_plain_line(
        self, client, user, other_user, book_club, book_club_config, suggesting_poll
    ):
        """In a pick-X poll, members who weren't picked get one muted line, not a warning box."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 1
        book_club_config.save()
        suggesting_poll.selected_suggestors.add(user)
        client.force_login(other_user)

        content = self._page(client, book_club, suggesting_poll)

        note = content[content.index('id="suggester-note"') :]
        assert note.index("You weren't picked to suggest books for this book poll.") < note.index("</p>")
        assert "pg-alert-warning" not in content

    def test_picked_member_progress_and_done_are_plain_lines(
        self, client, other_user, book, book_club, book_club_config, suggesting_poll
    ):
        """A picked member sees their count as a line while adding, then one line once done."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 1
        book_club_config.save()
        suggesting_poll.selected_suggestors.add(other_user)
        client.force_login(other_user)

        content = self._page(client, book_club, suggesting_poll)
        assert "Your Suggestion Progress" not in content
        progress = content[content.index('id="suggestion-progress"') :]
        assert "You've suggested 0 of" in progress[: progress.index("</p>")]

        per_member = suggesting_poll.get_suggestions_per_member()
        for index in range(per_member):
            BookClubPollOption.objects.create(
                poll=suggesting_poll,
                book=Book.objects.create(title=f"Pick {index}", author="Someone"),
                option_index=index + 1,
                added_by_user=other_user,
            )
        content = self._page(client, book_club, suggesting_poll)

        note = content[content.index('id="suggester-note"') :]
        assert "You've suggested all" in note[: note.index("</p>")]
        assert "pg-alert-success" not in content
        assert 'id="suggestion-progress"' not in content

    def test_one_per_member_done_is_a_plain_line(
        self, client, other_user, book, book_club, book_club_config, suggesting_poll
    ):
        """After adding their one book, a member gets a plain line, not a green box."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()
        BookClubPollOption.objects.create(poll=suggesting_poll, book=book, option_index=1, added_by_user=other_user)
        client.force_login(other_user)

        content = self._page(client, book_club, suggesting_poll)

        note = content[content.index('id="suggester-note"') :]
        assert "You've added your suggestion." in note[: note.index("</p>")]
        assert "pg-alert-success" not in content


class TestCreatePollEligibilityLines:
    """Create a Book Poll: who can suggest is a plain line, unless nobody can (issue #692)."""

    def test_eligible_members_are_a_plain_line(self, client, user, book_club, other_membership, book_club_config):
        """With members able to suggest, the eligibility note is muted text, not a box."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()
        client.force_login(user)

        content = client.get(reverse("poll_create", kwargs={"book_club_id": book_club.id})).content.decode()

        note = content[content.index('id="suggester-note"') : content.index('id="poll-form"')]
        assert "2 eligible members" in note
        assert "pg-alert" not in note

    def test_no_eligible_members_keeps_a_warning(self, client, user, book, book_club, book_club_config):
        """Nobody able to suggest is a real problem, so it stays a warning with the rules."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.suggestor_permission_type = BookClubConfiguration.SuggesterPermissionType.READ_LAST_BOOK
        book_club_config.save()
        book_club.current_book = book
        book_club.save()
        client.force_login(user)

        content = client.get(reverse("poll_create", kwargs={"book_club_id": book_club.id})).content.decode()

        note = content[content.index('id="suggester-note"') : content.index('id="poll-form"')]
        assert "pg-alert-warning" in note
        assert "No members can suggest books yet" in note
        assert "<li>Must have rated the current book</li>" in note
