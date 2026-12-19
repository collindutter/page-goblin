"""Custom form widgets for the core app."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import forms

if TYPE_CHECKING:
    from collections.abc import Mapping

    from django.core.files import File


class StarRatingWidget(forms.NumberInput):
    """Render ten radio inputs for ratings from 0.5 to 5 stars."""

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
            mask_class = "pg-mask-half-1" if i % 2 == 1 else "pg-mask-half-2"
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
    """Render a reading-progress slider from 0 to 100 percent."""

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
            "class": "pg-range pg-range-primary w-full",
            "aria-label": "Reading progress",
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
            "class": "pg-input pg-input-bordered w-24",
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


class WordRatingWidget(forms.Widget):
    """Render a member's own rating words as a row of buttons backed by radio inputs.

    Each word's value is its number from 1, worst first.
    """

    template_name = "widgets/word_rating.html"

    def __init__(self, words: list[str], attrs: dict | None = None) -> None:
        """Initialize the widget with the member's words.

        Args:
            words: The words from worst to best.
            attrs: Additional HTML attributes
        """
        super().__init__(attrs)
        self.words = list(words)

    def get_context(self, name: str, value: str | float | None, attrs: dict | None) -> dict:
        """Get the context for rendering the widget, marking the chosen word.

        Args:
            name: The field name
            value: The chosen word's number, or None
            attrs: Additional HTML attributes

        Returns:
            Context dictionary for template rendering
        """
        context = super().get_context(name, value, attrs)
        try:
            current = int(float(value)) if value not in (None, "") else None
        except ValueError, TypeError:
            current = None
        context["widget"]["word_options"] = [
            {"value": number, "label": word, "checked": number == current} for number, word in enumerate(self.words, 1)
        ]
        return context

    def value_from_datadict(
        self,
        data: Mapping[str, str],
        files: Mapping[str, File],  # noqa: ARG002
        name: str,
    ) -> str | None:
        """Extract the chosen word's number from form submission data."""
        value = data.get(name)
        return str(value) if value not in (None, "") else None
