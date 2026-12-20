"""Tests for feedback email sending."""

from datetime import datetime
from io import BytesIO
from unittest import mock

import pytest
from django.core import mail
from django.core.files.base import ContentFile
from django.utils import timezone
from PIL import Image

from core.models import User, UserFeedback
from core.utils import send_feedback_email


@pytest.fixture
def user(db):
    """Create a test user."""
    return User.objects.create_user(
        username="testuser",
        email="testuser@example.com",
        password="testpass123",
    )


@pytest.fixture
def feedback_without_screenshot(user):
    """Create feedback without screenshot."""
    return UserFeedback.objects.create(
        user=user,
        feedback_type="bug",
        description="This is a test bug report without screenshot.",
    )


@pytest.fixture
def feedback_with_screenshot(user):
    """Create feedback with screenshot."""
    # Create a test image
    image = Image.new("RGB", (100, 100), color="red")
    image_file = BytesIO()
    image.save(image_file, format="JPEG")
    image_file.seek(0)

    feedback = UserFeedback.objects.create(
        user=user,
        feedback_type="idea",
        description="This is a test idea with a screenshot.",
    )
    feedback.screenshot.save("test_screenshot.jpg", ContentFile(image_file.getvalue()), save=True)
    return feedback


@pytest.mark.django_db
class TestSendFeedbackEmail:
    """Tests for send_feedback_email utility function."""

    def test_sends_email_successfully(self, feedback_without_screenshot, settings):
        """Test email is sent successfully for feedback without screenshot."""
        settings.FEEDBACK_RECIPIENT_EMAILS = ["admin1@example.com", "admin2@example.com"]
        settings.DEFAULT_FROM_EMAIL = "noreply@pagegoblin.club"

        result = send_feedback_email(feedback_without_screenshot)

        assert result is True
        assert len(mail.outbox) == 1

        email = mail.outbox[0]
        assert email.subject == "[PageGoblin Feedback] Bug from testuser"
        assert email.from_email == "noreply@pagegoblin.club"
        assert email.to == ["admin1@example.com", "admin2@example.com"]

    def test_email_contains_correct_content(self, feedback_without_screenshot):
        """Test email body contains all required information."""
        send_feedback_email(feedback_without_screenshot)

        email = mail.outbox[0]
        body = email.body

        # Check plain text body
        assert "testuser" in body
        assert "testuser@example.com" in body
        assert "Bug" in body
        assert "This is a test bug report without screenshot." in body

        # Check HTML alternative
        assert len(email.alternatives) == 1
        html_content = str(email.alternatives[0][0])
        assert "testuser" in html_content
        assert "Bug" in html_content
        assert "#ef4444" in html_content  # Bug badge color (red)

    def test_email_with_screenshot_attachment(self, feedback_with_screenshot):
        """Test email includes screenshot as attachment."""
        result = send_feedback_email(feedback_with_screenshot)

        assert result is True
        email = mail.outbox[0]
        assert len(email.attachments) == 1

        attachment = email.attachments[0]
        # Filename is UUID-based, check it ends with .jpg
        assert attachment[0].endswith(".jpg")
        assert attachment[2] == "image/jpeg"

    def test_all_feedback_types_have_correct_colors(self, user):
        """Test different feedback types have correct badge colors in HTML."""
        feedback_types = [
            ("idea", "#3b82f6"),  # blue
            ("bug", "#ef4444"),  # red
            ("challenge", "#f59e0b"),  # orange
        ]

        for feedback_type, expected_color in feedback_types:
            feedback = UserFeedback.objects.create(
                user=user,
                feedback_type=feedback_type,
                description=f"Test {feedback_type} feedback",
            )

            send_feedback_email(feedback)

            email = mail.outbox[-1]
            html_content = str(email.alternatives[0][0])
            assert expected_color in html_content, f"Expected color {expected_color} for {feedback_type}"

    def test_email_contains_admin_link(self, feedback_without_screenshot, settings):
        """Test email contains link to admin panel."""
        settings.SITE_URL = "https://pagegoblin.club"

        send_feedback_email(feedback_without_screenshot)

        email = mail.outbox[0]
        html_content = str(email.alternatives[0][0])
        expected_link = f"https://pagegoblin.club/admin/core/userfeedback/{feedback_without_screenshot.id}/change/"
        assert expected_link in html_content

    def test_handles_email_sending_failure(self, feedback_without_screenshot):
        """Test function returns False when email sending fails."""
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=Exception("SMTP error")):
            result = send_feedback_email(feedback_without_screenshot)

            assert result is False

    def test_handles_screenshot_attachment_failure(self, feedback_with_screenshot):
        """Test email still sends if screenshot attachment fails."""
        # Mock the attach method to raise an exception when trying to read the file
        with mock.patch("django.core.mail.EmailMultiAlternatives.attach", side_effect=OSError("Attachment error")):
            result = send_feedback_email(feedback_with_screenshot)

            # Email should still be sent (the exception is caught and logged)
            assert result is True
            assert len(mail.outbox) == 1
            # No attachments due to the error
            assert len(mail.outbox[0].attachments) == 0

    def test_email_preserves_line_breaks_in_description(self, user):
        """Test multiline descriptions preserve formatting in email."""
        feedback = UserFeedback.objects.create(
            user=user,
            feedback_type="bug",
            description="Line 1\\nLine 2\\nLine 3",
        )

        send_feedback_email(feedback)

        email = mail.outbox[0]
        html_content = str(email.alternatives[0][0])
        assert "white-space: pre-wrap" in html_content

    def test_email_sent_with_correct_timestamp(self, feedback_without_screenshot):
        """Test email includes correctly formatted timestamp."""
        # Set a specific timestamp
        feedback_without_screenshot.created_at = datetime(2024, 1, 15, 10, 30, 0, tzinfo=timezone.UTC)
        feedback_without_screenshot.save()

        send_feedback_email(feedback_without_screenshot)

        email = mail.outbox[0]
        assert "2024-01-15" in email.body
        assert "10:30:00" in email.body

    def test_email_shows_screenshot_indicator(self, feedback_with_screenshot):
        """Test HTML email indicates when screenshot is attached."""
        send_feedback_email(feedback_with_screenshot)

        email = mail.outbox[0]
        html_content = str(email.alternatives[0][0])
        assert "Screenshot attached" in html_content

    def test_email_no_screenshot_indicator_when_missing(self, feedback_without_screenshot):
        """Test HTML email doesn't show screenshot indicator when no screenshot."""
        send_feedback_email(feedback_without_screenshot)

        email = mail.outbox[0]
        html_content = str(email.alternatives[0][0])
        assert "Screenshot attached" not in html_content
