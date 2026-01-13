"""Tests for feedback-related forms."""

from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from core.forms import UserFeedbackForm


@pytest.mark.django_db
class TestUserFeedbackForm:
    """Tests for UserFeedbackForm."""

    def test_valid_form_without_screenshot(self):
        """Test form is valid with required fields and no screenshot."""
        form_data = {
            "feedback_type": "idea",
            "description": "This is a great idea for a new feature!",
        }
        form = UserFeedbackForm(data=form_data)
        assert form.is_valid()
        assert form.cleaned_data["feedback_type"] == "idea"
        assert form.cleaned_data["description"] == "This is a great idea for a new feature!"
        assert form.cleaned_data.get("screenshot") is None

    def test_valid_form_with_screenshot(self):
        """Test form is valid with screenshot."""
        # Create a valid image file
        image = Image.new("RGB", (100, 100), color="red")
        image_file = BytesIO()
        image.save(image_file, format="JPEG")
        image_file.seek(0)

        screenshot = SimpleUploadedFile(
            "test_screenshot.jpg",
            image_file.read(),
            content_type="image/jpeg",
        )

        form_data = {
            "feedback_type": "bug",
            "description": "Found a bug in the application",
        }
        form = UserFeedbackForm(data=form_data, files={"screenshot": screenshot})  # type: ignore[arg-type]
        assert form.is_valid()
        assert form.cleaned_data["screenshot"] is not None

    def test_all_feedback_types(self):
        """Test all feedback type choices are valid."""
        feedback_types = ["idea", "bug", "challenge"]

        for feedback_type in feedback_types:
            form_data = {
                "feedback_type": feedback_type,
                "description": f"Testing {feedback_type} feedback",
            }
            form = UserFeedbackForm(data=form_data)
            assert form.is_valid(), f"Form should be valid for feedback_type: {feedback_type}"

    def test_missing_feedback_type(self):
        """Test form is invalid without feedback_type."""
        form_data = {
            "description": "Missing feedback type",
        }
        form = UserFeedbackForm(data=form_data)
        assert not form.is_valid()
        assert "feedback_type" in form.errors

    def test_missing_description(self):
        """Test form is invalid without description."""
        form_data = {
            "feedback_type": "idea",
        }
        form = UserFeedbackForm(data=form_data)
        assert not form.is_valid()
        assert "description" in form.errors

    def test_description_max_length(self):
        """Test description field enforces max length."""
        form_data = {
            "feedback_type": "idea",
            "description": "a" * 5001,  # Exceeds 5000 char limit
        }
        form = UserFeedbackForm(data=form_data)
        assert not form.is_valid()
        assert "description" in form.errors

    def test_description_at_max_length(self):
        """Test description field accepts max length."""
        form_data = {
            "feedback_type": "idea",
            "description": "a" * 5000,  # Exactly at limit
        }
        form = UserFeedbackForm(data=form_data)
        assert form.is_valid()

    def test_screenshot_too_large(self):
        """Test screenshot validation fails for files over 10MB."""
        # Create an image that exceeds 10MB when saved
        image = Image.new("RGB", (5000, 5000), color="red")
        image_file = BytesIO()
        image.save(image_file, format="JPEG", quality=100)
        image_file.seek(0)

        # Manually set size to exceed limit
        screenshot = SimpleUploadedFile(
            "huge_screenshot.jpg",
            image_file.read(),
            content_type="image/jpeg",
        )
        screenshot.size = 11 * 1024 * 1024  # 11MB

        form_data = {
            "feedback_type": "bug",
            "description": "Screenshot too large",
        }
        form = UserFeedbackForm(data=form_data, files={"screenshot": screenshot})  # type: ignore[arg-type]
        assert not form.is_valid()
        assert "screenshot" in form.errors

    def test_screenshot_invalid_format(self):
        """Test screenshot validation fails for non-image files."""
        # Create a text file disguised as an image
        text_file = SimpleUploadedFile(
            "not_an_image.jpg",
            b"This is not an image",
            content_type="image/jpeg",
        )

        form_data = {
            "feedback_type": "bug",
            "description": "Invalid screenshot format",
        }
        form = UserFeedbackForm(data=form_data, files={"screenshot": text_file})  # type: ignore[arg-type]
        assert not form.is_valid()
        assert "screenshot" in form.errors

    def test_invalid_feedback_type(self):
        """Test form is invalid with non-existent feedback type."""
        form_data = {
            "feedback_type": "invalid_type",
            "description": "Test invalid type",
        }
        form = UserFeedbackForm(data=form_data)
        assert not form.is_valid()
        assert "feedback_type" in form.errors

    def test_empty_description(self):
        """Test form is invalid with empty description."""
        form_data = {
            "feedback_type": "idea",
            "description": "",
        }
        form = UserFeedbackForm(data=form_data)
        assert not form.is_valid()
        assert "description" in form.errors

    def test_whitespace_only_description(self):
        """Test form validation with whitespace-only description."""
        form_data = {
            "feedback_type": "idea",
            "description": "   ",
        }
        form = UserFeedbackForm(data=form_data)
        # Django's required validation should catch this
        assert not form.is_valid()
        assert "description" in form.errors
