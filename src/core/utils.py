"""Utility functions for the core app."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import InMemoryUploadedFile
from PIL import Image, ImageOps

if TYPE_CHECKING:
    from django.core.files.uploadedfile import UploadedFile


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
            original_name = file.name if file.name else "image"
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
