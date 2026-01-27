"""Tests for custom permission_required decorator behavior.

These tests verify that the custom decorator returns 404 for authenticated users
without permission, instead of redirecting to login (which causes infinite loops).
"""

from http import HTTPStatus
from uuid import uuid4

import pytest
from django.urls import reverse


@pytest.mark.smoke
class TestPermissionDecoratorReturns404:
    """Test that authenticated users without permission get 404, not a redirect."""

    def test_nonmember_accessing_book_club_gets_404(self, client, other_user, book_club):
        """Authenticated non-member should get 404, not redirect to login."""
        client.force_login(other_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_nonmember_accessing_poll_gets_404(self, client, other_user, book_club, poll):
        """Authenticated non-member should get 404 when accessing poll."""
        client.force_login(other_user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_nonmember_accessing_members_page_gets_404(self, client, other_user, book_club):
        """Authenticated non-member should get 404 when accessing members page."""
        client.force_login(other_user)
        url = reverse("book_club_members", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_nonmember_accessing_books_list_gets_404(self, client, other_user, book_club):
        """Authenticated non-member should get 404 when accessing books list."""
        client.force_login(other_user)
        url = reverse("book_club_books_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_nonmember_accessing_activity_list_gets_404(self, client, other_user, book_club):
        """Authenticated non-member should get 404 when accessing activity list."""
        client.force_login(other_user)
        url = reverse("activity_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_nonexistent_book_club_gets_404(self, client, user):
        """Authenticated user accessing nonexistent book club should get 404."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": uuid4()})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.smoke
class TestPermissionDecoratorRedirectsUnauthenticated:
    """Test that unauthenticated users still get redirected to login."""

    def test_unauthenticated_user_redirected_to_login(self, client, book_club):
        """Unauthenticated user should be redirected to login."""
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_unauthenticated_user_redirected_for_poll(self, client, book_club, poll):
        """Unauthenticated user should be redirected to login for poll access."""
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url


@pytest.mark.smoke
class TestPermissionDecoratorAllowsAuthorized:
    """Test that authorized users can access resources normally."""

    def test_member_can_access_book_club(self, client, user, book_club):
        """Member should be able to access book club detail."""
        client.force_login(user)
        url = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_member_can_access_poll(self, client, user, book_club, poll):
        """Member should be able to access poll detail."""
        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_member_can_access_members_page(self, client, user, book_club):
        """Member should be able to access members page."""
        client.force_login(user)
        url = reverse("book_club_members", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK
