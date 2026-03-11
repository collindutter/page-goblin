"""Custom form widgets for the core app."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import forms

if TYPE_CHECKING:
    from collections.abc import Mapping

    from django.core.files import File


class StarRatingWidget(forms.NumberInput):
    """Widget that renders a daisyUI star rating component with half-star support.

    Renders 10 radio inputs for 5 stars with half-star precision (0.5-5.0).
    """

    template_name = "widgets/star_rating.html"
    input_type = "radio"

    def get_context(self, name: str, value: str | float | None, attrs: dict | None) -> dict:
        """Get the context for rendering the widget.

        Args:
            name: The field name
            value: The current value (0.5-5.0) or None
            attrs: Additional HTML attributes

        Returns:
            Context dictionary for template rendering
        """
        context = super().get_context(name, value, attrs)

        # Parse the current value
        current_value = None
        if value is not None and value != "":
            try:
                current_value = float(value)
            except ValueError, TypeError:
                current_value = None

        # Generate star options (0.5, 1.0, 1.5, 2.0, ..., 5.0)
        star_options = []
        for i in range(1, 11):  # 10 half-stars total
            star_value = i * 0.5
            is_checked = current_value == star_value if current_value is not None else False
            # Alternate between mask-half-1 and mask-half-2
            mask_class = "mask-half-1" if i % 2 == 1 else "mask-half-2"
            # Generate aria-label
            aria_label = f"{star_value} star" if star_value == 1.0 else f"{star_value} stars"

            star_options.append(
                {
                    "value": star_value,
                    "mask_class": mask_class,
                    "checked": is_checked,
                    "aria_label": aria_label,
                }
            )

        context["widget"]["star_options"] = star_options
        return context

    def value_from_datadict(
        self,
        data: Mapping[str, str],
        files: Mapping[str, File],  # noqa: ARG002
        name: str,
    ) -> str | None:
        """Extract the value from form submission data.

        Args:
            data: Form submission data
            files: File upload data
            name: The field name

        Returns:
            Rating value as string (0.5-5.0) or None
        """
        value = data.get(name)
        if value:
            return value
        return None


class ProgressSliderWidget(forms.NumberInput):
    """Widget that renders a DaisyUI range slider for reading progress (0-100%)."""

    template_name = "widgets/progress_slider.html"
    input_type = "range"

    def __init__(self, attrs: dict | None = None) -> None:
        """Initialize the widget with default attributes.

        Args:
            attrs: Additional HTML attributes to merge with defaults
        """
        default_attrs = {
            "min": "0",
            "max": "100",
            "step": "1",
            "class": "range range-primary w-full",
            "data-model": "progress",
        }
        if attrs:
            default_attrs.update(attrs)
        super().__init__(attrs=default_attrs)


class VotingTypeSelectWidget(forms.Select):
    """Widget that renders a select with an info icon that opens a modal.

    The modal must be included separately in the page template with id="voting_type_info_modal".
    """

    template_name = "widgets/voting_type_select.html"


class NumericRatingWidget(forms.NumberInput):
    """Widget that renders a simple numeric input for 0-10 rating scale."""

    template_name = "widgets/numeric_rating.html"

    def __init__(self, attrs: dict | None = None) -> None:
        """Initialize the widget with default attributes.

        Args:
            attrs: Additional HTML attributes to merge with defaults
        """
        default_attrs = {
            "type": "number",
            "min": "0",
            "max": "10",
            "step": "0.1",
            "class": "input input-bordered w-24",
            "placeholder": "0-10",
            "data-model": "rating",  # Bind to Datastar signal for form submission
        }
        if attrs:
            default_attrs.update(attrs)
        super().__init__(attrs=default_attrs)

    def get_context(self, name: str, value: str | float | None, attrs: dict | None) -> dict:
        """Get the context for rendering the widget.

        Args:
            name: The field name
            value: The current value (0-10) or None
            attrs: Additional HTML attributes

        Returns:
            Context dictionary for template rendering
        """
        context = super().get_context(name, value, attrs)
        context["widget"]["max_value"] = 10
        return context
