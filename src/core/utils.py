"""Utility functions for the core app."""

from __future__ import annotations

import io
import logging
from typing import TYPE_CHECKING

import markdown
import nh3
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.core.mail import EmailMultiAlternatives
from django.utils.safestring import SafeString, mark_safe
from markdown.extensions import Extension
from PIL import Image, ImageOps

if TYPE_CHECKING:
    from django.core.files.uploadedfile import UploadedFile

    from core.models import UserFeedback

logger = logging.getLogger(__name__)


def validate_image_file(file: UploadedFile) -> None:
    """Validate uploaded image file.

    Validates:
    - File size (max 10MB)
    - Format (PNG/JPEG only)
    - File is actually an image

    Args:
        file: The uploaded file to validate.

    Raises:
        ValidationError: If validation fails.
    """
    max_file_size = 10 * 1024 * 1024  # 10MB in bytes

    # Check file size
    if file.size and file.size > max_file_size:
        msg = "Image file size cannot exceed 10MB."
        raise ValidationError(msg)

    # Verify file is actually an image (PIL will validate format)
    try:
        Image.open(file)
        file.seek(0)  # Reset file pointer
    except Exception as exc:
        msg = "Invalid image file."
        raise ValidationError(msg) from exc


def process_profile_image(file: UploadedFile, max_size: tuple[int, int] = (400, 400)) -> InMemoryUploadedFile:
    """Process and resize uploaded profile image.

    Resizes image to fit within max_size while maintaining aspect ratio.
    Converts to RGB mode if necessary (for PNG with transparency).
    Applies EXIF orientation correction to prevent rotated images.
    Saves as JPEG, iteratively compressing to ensure final size is under 5MB.

    Args:
        file: The uploaded image file.
        max_size: Maximum dimensions (width, height). Defaults to 400x400.

    Returns:
        Processed InMemoryUploadedFile ready for saving.

    Raises:
        ValidationError: If image cannot be compressed below 5MB at minimum quality (60%).
    """
    # Open image
    img = Image.open(file)

    # Apply EXIF orientation correction
    img = ImageOps.exif_transpose(img) or img

    # Handle animated images (GIF, WEBP, APNG) by extracting first frame
    if hasattr(img, "n_frames") and img.n_frames > 1:
        img.seek(0)  # Ensure we're on the first frame

    # Convert RGBA to RGB (for PNGs with transparency)
    if img.mode in ("RGBA", "LA", "P"):
        # Create white background
        background = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "P":
            img = img.convert("RGBA")
        background.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")

    # Resize maintaining aspect ratio
    img.thumbnail(max_size, Image.Resampling.LANCZOS)

    # Iteratively compress to ensure final size is under 5MB
    target_size = 5 * 1024 * 1024  # 5MB in bytes
    quality = 85
    min_quality = 60

    while quality >= min_quality:
        output = io.BytesIO()
        img.save(output, format="JPEG", quality=quality, optimize=True)

        if output.getbuffer().nbytes <= target_size:
            # Success! Image is under 5MB
            output.seek(0)

            # Create new InMemoryUploadedFile
            original_name = file.name or "image"
            base_name = original_name.rsplit(".", 1)[0]
            return InMemoryUploadedFile(
                output,
                "ImageField",
                f"{base_name}.jpg",
                "image/jpeg",
                output.getbuffer().nbytes,
                None,
            )

        # Too large, reduce quality and try again
        quality -= 5

    # Failed to compress under 5MB even at minimum quality
    msg = "Image is too large. Even after compression, it exceeds 5MB. Please use a smaller image."
    raise ValidationError(msg)


def send_feedback_email(feedback: UserFeedback) -> bool:
    """Send feedback notification email to admins.

    Args:
        feedback: UserFeedback instance with user, type, description, and optional screenshot

    Returns:
        True if email sent successfully, False otherwise
    """
    # Email subject
    subject = f"[PageGoblin Feedback] {feedback.get_feedback_type_display()} from {feedback.user.username}"

    # Version info
    version_str = f"Version: {feedback.git_commit_sha}" if feedback.git_commit_sha else ""

    # Plain text body
    text_body = f"""
New feedback submission from {feedback.user.username} ({feedback.user.email})

Type: {feedback.get_feedback_type_display()}
Submitted: {feedback.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")}
{version_str}

Description:
{feedback.description}

User Profile: {settings.SITE_URL}/admin/core/user/{feedback.user.id}/change/
"""

    # HTML body with styling
    type_colors = {
        "idea": "#3b82f6",  # blue
        "bug": "#ef4444",  # red
        "challenge": "#f59e0b",  # orange
    }
    badge_color = type_colors.get(feedback.feedback_type, "#6b7280")

    # Badge style (split to avoid line length issues)
    badge_style = f"background: {badge_color}; color: white; padding: 4px 8px; border-radius: 4px; font-size: 14px;"

    # Description paragraph style
    desc_style = f"white-space: pre-wrap; background: #f9fafb; padding: 15px; border-left: 4px solid {badge_color};"

    # Admin link URL
    admin_url = f"{settings.SITE_URL}/admin/core/userfeedback/{feedback.id}/change/"

    # Version HTML snippet
    version_html = ""
    if feedback.git_commit_sha:
        version_html = f'<p style="margin: 5px 0;"><strong>Version:</strong> <code>{feedback.git_commit_sha}</code></p>'

    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #1f2937;">New Feedback Submission</h2>

            <div style="background: #f3f4f6; padding: 15px; border-radius: 8px; margin: 20px 0;">
                <p style="margin: 5px 0;">
                    <strong>From:</strong> {feedback.user.username} ({feedback.user.email})
                </p>
                <p style="margin: 5px 0;">
                    <strong>Type:</strong>
                    <span style="{badge_style}">
                        {feedback.get_feedback_type_display()}
                    </span>
                </p>
                <p style="margin: 5px 0;">
                    <strong>Submitted:</strong> {feedback.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")}
                </p>
                {version_html}
            </div>

            <div style="margin: 20px 0;">
                <h3 style="color: #374151;">Description:</h3>
                <p style="{desc_style}">
{feedback.description}
                </p>
            </div>

            {"<p><strong>Screenshot attached</strong></p>" if feedback.screenshot else ""}

            <div style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #e5e7eb;">
                <a href="{admin_url}" style="color: #3b82f6; text-decoration: none;">
                    View in Admin Panel
                </a>
            </div>
        </div>
    </body>
    </html>
    """

    # Create email
    email = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=settings.FEEDBACK_RECIPIENT_EMAILS,
    )
    email.attach_alternative(html_body, "text/html")

    # Attach screenshot if provided
    if feedback.screenshot:
        try:
            email.attach(
                (feedback.screenshot.name or "screenshot.jpg").split("/")[-1],
                feedback.screenshot.read(),
                "image/jpeg",
            )
            feedback.screenshot.seek(0)  # Reset file pointer
        except (OSError, AttributeError, ValueError) as e:
            logger.warning("Failed to attach screenshot to feedback email for %s: %s", feedback.id, e)

    # Send email
    try:
        email.send(fail_silently=False)
    except Exception:
        logger.exception("Failed to send feedback email for %s", feedback.id)
        return False
    else:
        return True


# Markdown that admins may use in club text: paragraphs, emphasis, lists, quotes, code and links.
# Headings come out as small bold lines inside a card (styled by .pg-markdown), never page titles.
MARKDOWN_TAGS = {
    "a",
    "blockquote",
    "br",
    "code",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "li",
    "ol",
    "p",
    "pre",
    "strong",
    "ul",
}
MARKDOWN_ATTRIBUTES = {"a": {"href", "title"}}
MARKDOWN_URL_SCHEMES = {"http", "https", "mailto"}


class _EscapeHtmlExtension(Extension):
    """Treat typed HTML as text, as it was before Markdown, so "<3" or "<your name>" stay visible."""

    def extendMarkdown(self, md: markdown.Markdown) -> None:  # noqa: N802 - Python-Markdown's API name
        """Turn off Markdown's raw HTML block and inline handling."""
        md.preprocessors.deregister("html_block")
        md.inlinePatterns.deregister("html")


def render_markdown(text: str) -> SafeString:
    """Render Markdown typed by a user as HTML that is safe to put in a page.

    Single line breaks are kept, so plain text written before Markdown support looks the
    same as it did with Django's linebreaks filter. Typed HTML shows as text, images are
    dropped, and links get rel="noopener noreferrer nofollow".

    Args:
        text: The Markdown source.

    Returns:
        Sanitized HTML, marked safe for templates.
    """
    html = markdown.markdown(text, extensions=["nl2br", "sane_lists", _EscapeHtmlExtension()], output_format="html")
    cleaned = nh3.clean(
        html,
        tags=MARKDOWN_TAGS,
        attributes=MARKDOWN_ATTRIBUTES,
        url_schemes=MARKDOWN_URL_SCHEMES,
        link_rel="noopener noreferrer nofollow",
    )
    return mark_safe(cleaned)  # noqa: S308 - nh3 has removed everything but the allowed tags
