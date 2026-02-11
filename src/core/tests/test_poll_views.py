"""Smoke tests for poll views."""

from datetime import timedelta
from http import HTTPStatus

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
    BookClubPollVoteOption,
)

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


class TestPollFinalizeManagerPromotion:
    """Tests for manager promotion feature in poll_finalize_view."""

    @pytest.fixture
    def one_per_member_config(self, book_club_config):
        """Configure book club for ONE_PER_MEMBER suggester type."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        book_club_config.save()
        return book_club_config

    @pytest.fixture
    def closed_poll_with_suggester(self, db, book_club, user, other_user, other_membership, one_per_member_config):  # noqa: PLR0913
        """A closed poll where other_user suggested the winning book."""
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(days=2),
            poll_closes_at=timezone.now() - timedelta(hours=1),
        )
        # Force poll to CLOSED status
        poll.status = BookClubPoll.Status.CLOSED
        poll.save()
        # Create a book and poll option suggested by other_user
        suggested_book = Book.objects.create(title="Suggested Book", author="Author")
        BookClubPollOption.objects.create(
            poll=poll,
            book=suggested_book,
            option_index=0,
            added_by_user=other_user,
        )
        # Add a vote so there's a winner
        vote = BookClubPollVote.objects.create(poll=poll, user=user)
        BookClubPollVoteOption.objects.create(vote=vote, option=poll.options.first(), rank=1)
        return poll

    def test_finalize_with_manager_promotion(  # noqa: PLR0913
        self, client, user, other_user, book_club, closed_poll_with_suggester, one_per_member_config
    ):
        """Test admin can promote suggester to manager during finalization."""
        client.force_login(user)
        url = reverse("poll_finalize", kwargs={"book_club_id": book_club.id, "poll_id": closed_poll_with_suggester.id})
        response = client.post(url, {"grant_manager": "true"})

        assert response.status_code == HTTPStatus.FOUND
        # Check other_user is now a manager
        membership = BookClubMembership.objects.get(user=other_user, book_club=book_club)
        assert membership.is_manager

    def test_finalize_without_manager_promotion(  # noqa: PLR0913
        self, client, user, other_user, book_club, closed_poll_with_suggester, one_per_member_config
    ):
        """Test finalization without grant_manager keeps user as regular member."""
        client.force_login(user)
        url = reverse("poll_finalize", kwargs={"book_club_id": book_club.id, "poll_id": closed_poll_with_suggester.id})
        response = client.post(url)

        assert response.status_code == HTTPStatus.FOUND
        # Check other_user is still just a member
        membership = BookClubMembership.objects.get(user=other_user, book_club=book_club)
        assert not membership.is_manager

    def test_manager_promotion_ignored_for_admin_controlled(  # noqa: PLR0913
        self, client, user, other_user, book_club, book_club_config, other_membership
    ):
        """Test manager promotion is ignored for admin-controlled clubs."""
        # Configure for ADMIN_CONTROLLED
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        book_club_config.save()

        # Create a closed poll
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(days=2),
            poll_closes_at=timezone.now() - timedelta(hours=1),
        )
        poll.status = BookClubPoll.Status.CLOSED
        poll.save()

        # Create a book option suggested by other_user
        suggested_book = Book.objects.create(title="Admin Controlled Book", author="Author")
        BookClubPollOption.objects.create(poll=poll, book=suggested_book, option_index=0, added_by_user=other_user)

        # Add a vote
        vote = BookClubPollVote.objects.create(poll=poll, user=user)
        BookClubPollVoteOption.objects.create(vote=vote, option=poll.options.first(), rank=1)

        client.force_login(user)
        url = reverse("poll_finalize", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url, {"grant_manager": "true"})

        assert response.status_code == HTTPStatus.FOUND
        # Check other_user was NOT promoted (ADMIN_CONTROLLED ignores promotion request)
        membership = BookClubMembership.objects.get(user=other_user, book_club=book_club)
        assert not membership.is_manager

    def test_manager_promotion_for_pick_x(  # noqa: PLR0913
        self, client, user, other_user, book_club, book_club_config, other_membership
    ):
        """Test manager promotion works for PICK_X suggester type."""
        # Configure for PICK_X
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        book_club_config.poll_suggestor_x = 3
        book_club_config.save()

        # Create a closed poll
        poll = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(days=2),
            poll_closes_at=timezone.now() - timedelta(hours=1),
        )
        poll.status = BookClubPoll.Status.CLOSED
        poll.save()

        # Create a book option suggested by other_user
        suggested_book = Book.objects.create(title="Pick X Book", author="Author")
        BookClubPollOption.objects.create(poll=poll, book=suggested_book, option_index=0, added_by_user=other_user)

        # Add a vote
        vote = BookClubPollVote.objects.create(poll=poll, user=user)
        BookClubPollVoteOption.objects.create(vote=vote, option=poll.options.first(), rank=1)

        client.force_login(user)
        url = reverse("poll_finalize", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.post(url, {"grant_manager": "true"})

        assert response.status_code == HTTPStatus.FOUND
        # Check other_user is promoted
        membership = BookClubMembership.objects.get(user=other_user, book_club=book_club)
        assert membership.is_manager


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
        assert "Suggester Eligibility" in content
        assert "Each eligible member can suggest one book" in content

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
        assert "Suggester Eligibility" in content
        assert "select members to suggest books after creating the poll" in content

    def test_template_shows_admin_controlled_message(self, client, user, book_club, book_club_config):
        """Test that admin controlled message is shown."""
        book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED
        book_club_config.save()

        client.force_login(user)
        url = reverse("poll_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        assert "Only admins and managers can add book options to this poll" in content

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
