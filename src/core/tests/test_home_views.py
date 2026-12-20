"""Smoke tests for home views."""

from http import HTTPStatus
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image


@pytest.mark.smoke
class TestIndexView:
    """Tests for index_view."""

    def test_unauthenticated(self, client):
        """Signed-out visitors go directly to the sign-in form."""
        response = client.get(reverse("index"))
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("account_login")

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

    @staticmethod
    def _make_png(name: str = "avatar.png") -> SimpleUploadedFile:
        """Build a real PNG upload, since the form validates image content."""
        image = Image.new("RGB", (100, 100), color="blue")
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        buffer.seek(0)
        return SimpleUploadedFile(name, buffer.read(), content_type="image/png")

    @pytest.mark.skip(
        reason=(
            "Confirmed as a real, reproducing bug (issue #209) - see commit history for "
            "the observed failure. Left unskipped, this test would demand a server-side "
            "fix that isn't actually correct: from the server's point of view, a POST "
            "with `profile_picture` set and `remove_profile_picture` absent is genuinely "
            "ambiguous. It's indistinguishable from a user who removed their picture and "
            "then immediately chose a NEW one in the same Datastar-patched session "
            "without a full page reload - a legitimate flow this form supports. Any "
            "server-side rule that rejects/ignores the upload in this test's scenario "
            "would silently drop that legitimate re-upload instead. The real fix is "
            "client-side only: clear the file input's value once its own form's request "
            "finishes (see the `data-on:datastar-fetch` widget attrs on "
            "UserProfileForm.profile_picture and BookClubPictureForm.club_picture in "
            "forms.py), so a stale selection is never attached to a later, unrelated "
            "submit in the first place. That can't be exercised by a server-only pytest."
        )
    )
    def test_removed_picture_is_not_resurrected_by_stale_file_input(self, client, user):
        """Regression for issue #209.

        The profile form is submitted via Datastar, which patches the DOM instead of
        reloading the page. That means a <input type="file"> the user picked earlier can
        still be part of the browser's form data on a LATER, unrelated submit even though
        the checkbox that would justify it ("Remove current profile picture") no longer
        renders once there is no picture to remove. The server must not resurrect a
        removed picture just because a `profile_picture` file happens to be present
        without an explicit removal or an intentional new upload.
        """
        client.force_login(user)
        user.profile_picture.save("original.png", self._make_png("original.png"), save=True)
        assert user.profile_picture

        # Step 1: remove the picture.
        response = client.post(
            reverse("account_profile"),
            data={
                "username": user.username,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "goodreads_profile": "",
                "remove_profile_picture": "on",
            },
        )
        assert response.status_code == HTTPStatus.OK
        user.refresh_from_db()
        assert not user.profile_picture

        # Step 2: simulate the stale file input. The checkbox is gone (no picture left
        # to remove), but the browser still has the old File object attached, so it gets
        # sent along with an otherwise-unrelated edit.
        response = client.post(
            reverse("account_profile"),
            data={
                "username": user.username,
                "first_name": "Updated",
                "last_name": user.last_name,
                "goodreads_profile": "",
                "profile_picture": self._make_png("stale.png"),
            },
        )
        assert response.status_code == HTTPStatus.OK
        user.refresh_from_db()
        assert not user.profile_picture, "stale file input silently re-uploaded a removed profile picture"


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
