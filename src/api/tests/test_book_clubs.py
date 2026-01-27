"""Tests for book club API endpoints."""

import json
from http import HTTPStatus


class TestListBookClubs:
    """Tests for listing book clubs."""

    def test_list_book_clubs_authenticated(self, api_client, auth_headers, api_book_club):
        """Test listing book clubs for authenticated user."""
        response = api_client.get("/api/v1/book-clubs/", **auth_headers)

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert len(data) == 1
        assert data[0]["name"] == "API Test Book Club"
        assert "shortcode" in data[0]
        assert "member_count" in data[0]

    def test_list_book_clubs_unauthenticated(self, api_client):
        """Test listing book clubs without authentication."""
        response = api_client.get("/api/v1/book-clubs/")

        assert response.status_code == HTTPStatus.UNAUTHORIZED


class TestCreateBookClub:
    """Tests for creating book clubs."""

    def test_create_book_club_success(self, api_client, auth_headers, api_user):
        """Test creating a new book club."""
        response = api_client.post(
            "/api/v1/book-clubs/",
            data=json.dumps({"name": "New Book Club"}),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.CREATED
        data = response.json()
        assert data["name"] == "New Book Club"
        assert "shortcode" in data
        assert "id" in data

    def test_create_book_club_unauthenticated(self, api_client):
        """Test creating book club without authentication."""
        response = api_client.post(
            "/api/v1/book-clubs/",
            data=json.dumps({"name": "New Book Club"}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED


class TestGetBookClub:
    """Tests for getting book club details."""

    def test_get_book_club_as_member(self, api_client, auth_headers, api_book_club):
        """Test getting book club details as a member."""
        response = api_client.get(f"/api/v1/book-clubs/{api_book_club.id}/", **auth_headers)

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["name"] == "API Test Book Club"
        assert data["id"] == str(api_book_club.id)

    def test_get_book_club_not_member(self, api_client, other_auth_headers, api_book_club):
        """Test getting book club details when not a member."""
        response = api_client.get(f"/api/v1/book-clubs/{api_book_club.id}/", **other_auth_headers)

        assert response.status_code == HTTPStatus.FORBIDDEN


class TestJoinBookClub:
    """Tests for joining book clubs."""

    def test_join_book_club_success(self, api_client, other_auth_headers, api_book_club):
        """Test joining a book club via shortcode."""
        response = api_client.post(
            "/api/v1/book-clubs/join/",
            data=json.dumps({"shortcode": api_book_club.shortcode}),
            content_type="application/json",
            **other_auth_headers,
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["id"] == str(api_book_club.id)

    def test_join_book_club_already_member(self, api_client, auth_headers, api_book_club):
        """Test joining a book club when already a member."""
        response = api_client.post(
            "/api/v1/book-clubs/join/",
            data=json.dumps({"shortcode": api_book_club.shortcode}),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.BAD_REQUEST

    def test_join_book_club_invalid_shortcode(self, api_client, auth_headers):
        """Test joining with invalid shortcode."""
        response = api_client.post(
            "/api/v1/book-clubs/join/",
            data=json.dumps({"shortcode": "INVALID"}),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.NOT_FOUND


class TestListMembers:
    """Tests for listing book club members."""

    def test_list_members_as_member(self, api_client, auth_headers, api_book_club, api_user):
        """Test listing members as a club member."""
        response = api_client.get(f"/api/v1/book-clubs/{api_book_club.id}/members/", **auth_headers)

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert len(data) == 1
        assert data[0]["username"] == api_user.username


class TestUpdateBookClub:
    """Tests for updating book clubs."""

    def test_update_book_club_as_admin(self, api_client, auth_headers, api_book_club):
        """Test updating book club as admin."""
        response = api_client.patch(
            f"/api/v1/book-clubs/{api_book_club.id}/",
            data=json.dumps({"name": "Updated Name"}),
            content_type="application/json",
            **auth_headers,
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert data["name"] == "Updated Name"

    def test_update_book_club_not_admin(self, api_client, other_auth_headers, api_book_club, other_api_user):
        """Test updating book club as non-admin member."""
        # First join the club
        api_book_club.add_member(other_api_user, added_by_user=other_api_user)

        response = api_client.patch(
            f"/api/v1/book-clubs/{api_book_club.id}/",
            data=json.dumps({"name": "Updated Name"}),
            content_type="application/json",
            **other_auth_headers,
        )

        assert response.status_code == HTTPStatus.FORBIDDEN


class TestLeaveBookClub:
    """Tests for leaving book clubs."""

    def test_leave_book_club_as_member(self, api_client, other_auth_headers, api_book_club, other_api_user):
        """Test leaving a book club as a regular member."""
        # First join the club
        api_book_club.add_member(other_api_user, added_by_user=other_api_user)

        response = api_client.post(f"/api/v1/book-clubs/{api_book_club.id}/leave/", **other_auth_headers)

        assert response.status_code == HTTPStatus.NO_CONTENT

    def test_leave_book_club_only_admin(self, api_client, auth_headers, api_book_club):
        """Test that the only admin cannot leave."""
        response = api_client.post(f"/api/v1/book-clubs/{api_book_club.id}/leave/", **auth_headers)

        assert response.status_code == HTTPStatus.BAD_REQUEST
