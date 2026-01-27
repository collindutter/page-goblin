"""Tests for poll API endpoints."""

import json
from datetime import timedelta
from http import HTTPStatus

from django.utils import timezone


class TestListPolls:
    """Tests for listing polls."""

    def test_list_polls_as_member(self, api_client, auth_headers, api_book_club, api_draft_poll):
        """Test listing polls as a club member."""
        response = api_client.get(f"/api/v1/book-clubs/{api_book_club.id}/polls/", **auth_headers)

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert len(data) == 1
        assert data[0]["title"] == "Draft Poll"

    def test_list_polls_not_member(self, api_client, other_auth_headers, api_book_club):
        """Test listing polls when not a member."""
        response = api_client.get(f"/api/v1/book-clubs/{api_book_club.id}/polls/", **other_auth_headers)

        assert response.status_code == HTTPStatus.FORBIDDEN


class TestGetPoll:
    """Tests for getting poll details."""

    def test_get_poll_details(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test getting poll details with options."""
        response = api_client.get(f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/", **auth_headers)

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["title"] == "Active Poll"
        assert len(data["options"]) == 2
        assert "user_has_voted" in data

    def test_get_poll_not_found(self, api_client, auth_headers, api_book_club):
        """Test getting non-existent poll."""
        fake_id = "00000000-0000-0000-0000-000000000000"
        response = api_client.get(f"/api/v1/book-clubs/{api_book_club.id}/polls/{fake_id}/", **auth_headers)

        assert response.status_code == HTTPStatus.NOT_FOUND


class TestCreatePoll:
    """Tests for creating polls."""

    def test_create_poll_as_admin(self, api_client, auth_headers, api_book_club):
        """Test creating a poll as admin."""
        poll_data = {
            "title": "New Poll",
            "voting_type": "standard",
            "poll_opens_at": (timezone.now() + timedelta(hours=1)).isoformat(),
            "poll_closes_at": (timezone.now() + timedelta(days=1)).isoformat(),
        }
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/",
            data=json.dumps(poll_data),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.CREATED
        data = response.json()
        assert data["title"] == "New Poll"
        assert data["status"] == "draft"

    def test_create_poll_not_admin(self, api_client, other_auth_headers, api_book_club, other_api_user):
        """Test creating a poll as non-admin member."""
        # Join as regular member
        api_book_club.add_member(other_api_user, added_by_user=other_api_user)

        poll_data = {
            "title": "New Poll",
            "voting_type": "standard",
            "poll_opens_at": (timezone.now() + timedelta(hours=1)).isoformat(),
            "poll_closes_at": (timezone.now() + timedelta(days=1)).isoformat(),
        }
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/",
            data=json.dumps(poll_data),
            content_type="application/json",
            **other_auth_headers,
        )

        assert response.status_code == HTTPStatus.FORBIDDEN


class TestAddPollOption:
    """Tests for adding poll options."""

    def test_add_option_to_draft_poll(self, api_client, auth_headers, api_book_club, api_draft_poll):
        """Test adding an option to a draft poll."""
        option_data = {"book_title": "New Book", "book_author": "New Author"}
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_draft_poll.id}/options/",
            data=json.dumps(option_data),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.CREATED
        data = response.json()
        assert data["book"]["title"] == "New Book"
        assert data["option_index"] == 1

    def test_add_option_to_active_poll(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test that options cannot be added to active polls."""
        option_data = {"book_title": "New Book", "book_author": "New Author"}
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/options/",
            data=json.dumps(option_data),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.BAD_REQUEST


class TestVoting:
    """Tests for poll voting."""

    def test_submit_vote(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test submitting a vote."""
        options = list(api_active_poll.options.all())
        vote_data = {"option_ranks": {str(options[0].id): 1, str(options[1].id): 2}}

        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/vote/",
            data=json.dumps(vote_data),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.CREATED
        data = response.json()
        assert len(data["options"]) == 2

    def test_submit_vote_twice(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test that voting twice is not allowed."""
        options = list(api_active_poll.options.all())
        vote_data = {"option_ranks": {str(options[0].id): 1}}

        # First vote
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/vote/",
            data=json.dumps(vote_data),
            content_type="application/json",
            **auth_headers,
        )
        assert response.status_code == HTTPStatus.CREATED

        # Second vote
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/vote/",
            data=json.dumps(vote_data),
            content_type="application/json",
            **auth_headers,
        )
        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_get_my_vote(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test getting user's vote."""
        # First submit a vote
        options = list(api_active_poll.options.all())
        vote_data = {"option_ranks": {str(options[0].id): 1}}
        api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/vote/",
            data=json.dumps(vote_data),
            content_type="application/json",
            **auth_headers,
        )

        # Get the vote
        response = api_client.get(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/my-vote/", **auth_headers
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert len(data["options"]) == 1

    def test_get_my_vote_not_voted(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test getting vote when user hasn't voted."""
        response = api_client.get(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/my-vote/", **auth_headers
        )

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_delete_my_vote(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test deleting user's vote."""
        # First submit a vote
        options = list(api_active_poll.options.all())
        vote_data = {"option_ranks": {str(options[0].id): 1}}
        api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/vote/",
            data=json.dumps(vote_data),
            content_type="application/json",
            **auth_headers,
        )

        # Delete the vote
        response = api_client.delete(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/my-vote/", **auth_headers
        )

        assert response.status_code == HTTPStatus.NO_CONTENT


class TestPollManagement:
    """Tests for poll management endpoints."""

    def test_cancel_poll(self, api_client, auth_headers, api_book_club, api_draft_poll):
        """Test cancelling a draft poll."""
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_draft_poll.id}/cancel/", **auth_headers
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["status"] == "cancelled"

    def test_finalize_poll_with_votes(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test finalizing (closing early) an active poll with votes."""
        # First submit a vote
        options = list(api_active_poll.options.all())
        vote_data = {"option_ranks": {str(options[0].id): 1}}
        api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/vote/",
            data=json.dumps(vote_data),
            content_type="application/json",
            **auth_headers,
        )

        # Finalize the poll
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/finalize/", **auth_headers
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["status"] == "closed"

    def test_finalize_poll_without_votes(self, api_client, auth_headers, api_book_club, api_active_poll):
        """Test that finalizing a poll without votes fails."""
        response = api_client.post(
            f"/api/v1/book-clubs/{api_book_club.id}/polls/{api_active_poll.id}/finalize/", **auth_headers
        )

        assert response.status_code == HTTPStatus.BAD_REQUEST
