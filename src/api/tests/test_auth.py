"""Tests for authentication API endpoints."""

import json
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model

User = get_user_model()


@pytest.fixture
def auth_user(db):
    """User with known password for auth testing."""
    return User.objects.create_user(
        username="authuser",
        email="auth@example.com",
        password="testpass123",  # noqa: S106
    )


class TestTokenObtain:
    """Tests for token obtain endpoint."""

    def test_obtain_token_success(self, api_client, auth_user):
        """Test obtaining JWT token with valid credentials."""
        response = api_client.post(
            "/api/v1/auth/token/",
            data=json.dumps({"username": "authuser", "password": "testpass123"}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert "access" in data
        assert "refresh" in data

    def test_obtain_token_invalid_credentials(self, api_client, auth_user):
        """Test token obtain with invalid credentials."""
        response = api_client.post(
            "/api/v1/auth/token/",
            data=json.dumps({"username": "authuser", "password": "wrongpass"}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED

    def test_obtain_token_nonexistent_user(self, api_client, db):
        """Test token obtain with nonexistent user."""
        response = api_client.post(
            "/api/v1/auth/token/",
            data=json.dumps({"username": "nouser", "password": "testpass"}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED


class TestTokenRefresh:
    """Tests for token refresh endpoint."""

    def test_refresh_token_success(self, api_client, auth_user):
        """Test refreshing JWT token."""
        # First obtain a token
        response = api_client.post(
            "/api/v1/auth/token/",
            data=json.dumps({"username": "authuser", "password": "testpass123"}),
            content_type="application/json",
        )
        refresh_token = response.json()["refresh"]

        # Refresh the token
        response = api_client.post(
            "/api/v1/auth/token/refresh/",
            data=json.dumps({"refresh": refresh_token}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.OK
        data = response.json()
        assert "access" in data

    def test_refresh_token_invalid(self, api_client):
        """Test refresh with invalid token."""
        response = api_client.post(
            "/api/v1/auth/token/refresh/",
            data=json.dumps({"refresh": "invalidtoken"}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED


class TestTokenVerify:
    """Tests for token verify endpoint."""

    def test_verify_token_success(self, api_client, auth_user):
        """Test verifying a valid JWT token."""
        # First obtain a token
        response = api_client.post(
            "/api/v1/auth/token/",
            data=json.dumps({"username": "authuser", "password": "testpass123"}),
            content_type="application/json",
        )
        access_token = response.json()["access"]

        # Verify the token
        response = api_client.post(
            "/api/v1/auth/token/verify/",
            data=json.dumps({"token": access_token}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.OK

    def test_verify_token_invalid(self, api_client):
        """Test verifying an invalid token."""
        response = api_client.post(
            "/api/v1/auth/token/verify/",
            data=json.dumps({"token": "invalidtoken"}),
            content_type="application/json",
        )

        assert response.status_code == HTTPStatus.UNAUTHORIZED
