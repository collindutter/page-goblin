"""Tests for feedback views."""

from http import HTTPStatus
from io import BytesIO
from unittest import mock

import pytest
from django.core import mail
from django.urls import reverse
from PIL import Image

from core.models import User, UserFeedback

# Constants
SCREENSHOT_MAX_SIZE = 800  # Maximum width/height for feedback screenshots


@pytest.fixture
def user(db):
    """Create a test user."""
    return User.objects.create_user(
        username="testuser",
        email="testuser@example.com",
        password="testpass123",  # noqa: S106
    )


@pytest.mark.django_db
class TestFeedbackView:
    """Tests for feedback_view."""

    def test_unauthenticated_redirects_to_login(self, client):
        """Test unauthenticated users are redirected to login."""
        response = client.get(reverse("feedback"))
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_shows_empty_form(self, client, user):
        """Test GET request shows empty feedback form."""
        client.force_login(user)
        response = client.get(reverse("feedback"))

        assert response.status_code == HTTPStatus.OK
        assert "form" in response.context
        assert response.context["form"].is_bound is False

    def test_post_valid_feedback_without_screenshot(self, client, user):
        """Test submitting valid feedback without screenshot."""
        client.force_login(user)

        response = client.post(
            reverse("feedback"),
            data={
                "feedback_type": "idea",
                "description": "This is a great idea for a new feature!",
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert UserFeedback.objects.filter(user=user).count() == 1

        feedback = UserFeedback.objects.get(user=user)
        assert feedback.feedback_type == "idea"
        assert feedback.description == "This is a great idea for a new feature!"
        assert not feedback.screenshot
        assert feedback.email_sent is True
        assert feedback.email_sent_at is not None

    def test_post_valid_feedback_with_screenshot(self, client, user):
        """Test submitting valid feedback with screenshot."""
        client.force_login(user)

        # Create a test image
        image = Image.new("RGB", (1000, 1000), color="blue")
        image_file = BytesIO()
        image.save(image_file, format="JPEG")
        image_file.seek(0)
        image_file.name = "test_screenshot.jpg"

        response = client.post(
            reverse("feedback"),
            data={
                "feedback_type": "bug",
                "description": "Found a bug in the application",
                "screenshot": image_file,
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert UserFeedback.objects.filter(user=user).count() == 1

        feedback = UserFeedback.objects.get(user=user)
        assert feedback.feedback_type == "bug"
        assert feedback.screenshot
        # Screenshot should be resized to max dimensions
        with Image.open(feedback.screenshot) as img:
            assert img.size[0] <= SCREENSHOT_MAX_SIZE
            assert img.size[1] <= SCREENSHOT_MAX_SIZE

    def test_post_sends_email(self, client, user):
        """Test that email is sent after successful submission."""
        client.force_login(user)

        client.post(
            reverse("feedback"),
            data={
                "feedback_type": "challenge",
                "description": "Usability issue description",
            },
        )

        assert len(mail.outbox) == 1
        email = mail.outbox[0]
        assert "challenging experience" in email.subject.lower()
        assert "testuser" in email.body

    def test_post_updates_email_sent_status(self, client, user):
        """Test that email_sent status is updated after successful email."""
        client.force_login(user)

        client.post(
            reverse("feedback"),
            data={
                "feedback_type": "idea",
                "description": "Test idea",
            },
        )

        feedback = UserFeedback.objects.get(user=user)
        assert feedback.email_sent is True
        assert feedback.email_sent_at is not None

    def test_post_handles_email_failure_gracefully(self, client, user):
        """Test feedback is still saved even if email sending fails."""
        client.force_login(user)

        with mock.patch("core.views.home.send_feedback_email", return_value=False):
            response = client.post(
                reverse("feedback"),
                data={
                    "feedback_type": "bug",
                    "description": "Test bug report",
                },
            )

        assert response.status_code == HTTPStatus.OK
        assert UserFeedback.objects.filter(user=user).count() == 1

        feedback = UserFeedback.objects.get(user=user)
        assert feedback.email_sent is False
        assert feedback.email_sent_at is None

    def test_post_shows_success_message(self, client, user):
        """Test success message is shown after submission."""
        client.force_login(user)

        response = client.post(
            reverse("feedback"),
            data={
                "feedback_type": "idea",
                "description": "Great idea!",
            },
            follow=True,
        )

        messages = list(response.context["messages"])
        assert len(messages) >= 1
        assert any("Thank you" in str(msg) for msg in messages)

    def test_post_shows_warning_on_email_failure(self, client, user):
        """Test warning message is shown when email fails."""
        client.force_login(user)

        with mock.patch("core.views.home.send_feedback_email", return_value=False):
            response = client.post(
                reverse("feedback"),
                data={
                    "feedback_type": "bug",
                    "description": "Test bug",
                },
                follow=True,
            )

        messages = list(response.context["messages"])
        assert len(messages) >= 1
        assert any("saved" in str(msg).lower() for msg in messages)

    def test_post_returns_empty_form_after_success(self, client, user):
        """Test form is reset after successful submission."""
        client.force_login(user)

        response = client.post(
            reverse("feedback"),
            data={
                "feedback_type": "idea",
                "description": "Test feedback",
            },
        )

        assert response.status_code == HTTPStatus.OK
        form = response.context["form"]
        assert not form.is_bound

    def test_post_invalid_feedback_type(self, client, user):
        """Test invalid feedback type shows error."""
        client.force_login(user)

        response = client.post(
            reverse("feedback"),
            data={
                "feedback_type": "invalid_type",
                "description": "Test description",
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert UserFeedback.objects.filter(user=user).count() == 0
        assert "form" in response.context
        assert response.context["form"].errors

    def test_post_missing_description(self, client, user):
        """Test missing description shows error."""
        client.force_login(user)

        response = client.post(
            reverse("feedback"),
            data={
                "feedback_type": "idea",
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert UserFeedback.objects.filter(user=user).count() == 0
        assert "description" in response.context["form"].errors

    def test_post_description_too_long(self, client, user):
        """Test description exceeding max length shows error."""
        client.force_login(user)

        response = client.post(
            reverse("feedback"),
            data={
                "feedback_type": "idea",
                "description": "a" * 5001,  # Exceeds 5000 char limit
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert UserFeedback.objects.filter(user=user).count() == 0

    def test_multiple_submissions_from_same_user(self, client, user):
        """Test user can submit multiple feedback entries."""
        client.force_login(user)

        submissions = [
            {"feedback_type": "idea", "description": "First feedback"},
            {"feedback_type": "bug", "description": "Second feedback"},
        ]

        for submission_data in submissions:
            client.post(reverse("feedback"), data=submission_data)

        assert UserFeedback.objects.filter(user=user).count() == len(submissions)

    def test_all_feedback_types_accepted(self, client, user):
        """Test all three feedback types are accepted."""
        client.force_login(user)

        feedback_types = ["idea", "bug", "challenge"]

        for feedback_type in feedback_types:
            client.post(
                reverse("feedback"),
                data={
                    "feedback_type": feedback_type,
                    "description": f"Test {feedback_type} feedback",
                },
            )

        assert UserFeedback.objects.filter(user=user).count() == len(feedback_types)
        assert set(UserFeedback.objects.values_list("feedback_type", flat=True)) == set(feedback_types)
