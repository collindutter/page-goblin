"""Smoke tests for home views."""

from http import HTTPStatus

import pytest
from django.urls import reverse


@pytest.mark.smoke
class TestIndexView:
    """Tests for index_view."""

    def test_unauthenticated(self, client):
        """Test index view shows landing page for anonymous users."""
        response = client.get(reverse("index"))
        assert response.status_code == HTTPStatus.OK

    def test_authenticated(self, client, user):
        """Test index view shows dashboard for authenticated users."""
        client.force_login(user)
        response = client.get(reverse("index"))
        assert response.status_code == HTTPStatus.OK


@pytest.mark.smoke
class TestProfileView:
    """Tests for profile_view."""

    def test_unauthenticated(self, client):
        """Test profile view redirects unauthenticated users to login."""
        response = client.get(reverse("account_profile"))
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_authenticated(self, client, user):
        """Test authenticated user can view profile page."""
        client.force_login(user)
        response = client.get(reverse("account_profile"))
        assert response.status_code == HTTPStatus.OK

    def test_post_authenticated(self, client, user):
        """Test authenticated user can submit profile form."""
        client.force_login(user)
        response = client.post(
            reverse("account_profile"),
            data={
                "username": user.username,
                "first_name": "Updated",
                "last_name": "Name",
                "goodreads_profile": "",
            },
        )
        assert response.status_code == HTTPStatus.OK


@pytest.mark.smoke
class TestUserRatingsView:
    """Tests for user_ratings_view."""

    def test_unauthenticated(self, client):
        """Test user ratings view redirects unauthenticated users to login."""
        response = client.get(reverse("user_ratings"))
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_authenticated(self, client, user):
        """Test authenticated user can view their ratings page."""
        client.force_login(user)
        response = client.get(reverse("user_ratings"))
        assert response.status_code == HTTPStatus.OK


@pytest.mark.smoke
class TestGlobalActivityListView:
    """Tests for global_activity_list_view."""

    def test_unauthenticated(self, client):
        """Test activity list view redirects unauthenticated users to login."""
        response = client.get(reverse("global_activity_list"))
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_authenticated(self, client, user):
        """Test authenticated user can view activity list page."""
        client.force_login(user)
        response = client.get(reverse("global_activity_list"))
        assert response.status_code == HTTPStatus.OK

    def test_authenticated_with_pagination(self, client, user):
        """Test activity list page with pagination parameter."""
        client.force_login(user)
        response = client.get(reverse("global_activity_list"), {"page": "1"})
        assert response.status_code == HTTPStatus.OK
