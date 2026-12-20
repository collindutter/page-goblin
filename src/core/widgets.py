"""Custom form widgets for the core app."""

from __future__ import annotations

import itertools
import math
from typing import TYPE_CHECKING, Protocol

from django import forms


class WordScaleLimits(Protocol):
    """What the word list editor needs to know about a word scale."""

    MIN_WORDS: int
    MAX_WORDS: int
    MAX_WORD_LENGTH: int
    TOP_VALUE: int

    def even_star_values(self, count: int) -> list[float]:
        """Evenly spaced star values, worst first."""
        ...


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

    The buttons run best first. Each word's value is its stored number from 1, counted from the worst word.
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
        # Shown best first; each word keeps its stored number (1 is the worst word).
        context["widget"]["word_options"] = [
            {"value": number, "label": word, "checked": number == current}
            for number, word in reversed(list(enumerate(self.words, 1)))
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


class WordListWidget(forms.Widget):
    """An editable list of a member's rating words, best first: one row per word, each with its star value.

    With JavaScript each row gets move up, move down and remove buttons, plus an add button, and shows
    what the word is worth in a 10-point club as the value changes. Without it the member still sees
    their words plus one spare empty row to add a word.
    """

    template_name = "widgets/word_list.html"
    EXAMPLES = ("gotta have it", "love it", "like it")
    VALUES_SUFFIX = "_values"

    def __init__(self, *, limits: WordScaleLimits, attrs: dict | None = None) -> None:
        """Initialize the widget with the limits it shows and enforces in the browser.

        Args:
            limits: The word scale's limits (CustomRatingScaleVersion): MIN_WORDS, MAX_WORDS,
                MAX_WORD_LENGTH, TOP_VALUE and even_star_values().
            attrs: Additional HTML attributes
        """
        super().__init__(attrs)
        self.min_words = limits.MIN_WORDS
        self.max_words = limits.MAX_WORDS
        self.max_length = limits.MAX_WORD_LENGTH
        self.top_value = limits.TOP_VALUE
        self.even_values = limits.even_star_values

    @staticmethod
    def star_text(value: object) -> str:
        """Show a star value without a trailing .0 (4.0 -> "4", 3.5 -> "3.5"), or "" for none."""
        if value in (None, ""):
            return ""
        try:
            number = float(value)  # type: ignore[arg-type]
        except ValueError, TypeError:
            return str(value)
        if not math.isfinite(number):
            return str(value)
        return str(int(number)) if number == int(number) else str(number)

    def format_value(self, value: object) -> list[tuple[str, str]]:  # type: ignore[override]
        """Return the rows as (word, star value) pairs, dropping rows with no word."""
        if value in (None, ""):
            return []
        rows = []
        for item in value if isinstance(value, list | tuple) else [value]:  # type: ignore[union-attr]
            word, stars = item if isinstance(item, list | tuple) else (item, "")
            if str(word).strip():
                rows.append((str(word), self.star_text(stars)))
        return rows

    def get_context(self, name: str, value: object, attrs: dict | None) -> dict:
        """Build one row per word, with example words and evenly spaced values when there are none yet.

        Args:
            name: The field name
            value: (word, star value) pairs, best first
            attrs: Additional HTML attributes

        Returns:
            Context dictionary for template rendering
        """
        context = super().get_context(name, value, attrs)  # type: ignore[arg-type]
        pairs = context["widget"]["value"]
        if pairs:
            rows = [{"value": word, "stars": stars, "placeholder": "", "spare": False} for word, stars in pairs]
            if len(rows) < self.max_words:
                rows.append({"value": "", "stars": "", "placeholder": "Add another word", "spare": True})
        else:
            even = [self.star_text(stars) for stars in reversed(self.even_values(len(self.EXAMPLES)))]
            rows = [
                {"value": "", "stars": stars, "placeholder": example, "spare": False}
                for example, stars in zip(self.EXAMPLES, even, strict=True)
            ]
        steps = range(self.top_value * 2, 0, -1)
        context["widget"].update(
            {
                "rows": rows,
                "values_name": name + self.VALUES_SUFFIX,
                "star_options": [self.star_text(step / 2) for step in steps],
                "min_words": self.min_words,
                "max_words": self.max_words,
                "max_length": self.max_length,
                "top_value": self.top_value,
            }
        )
        return context

    def value_from_datadict(
        self,
        data: Mapping[str, str],
        files: Mapping[str, File],
        name: str,
    ) -> list[tuple[str, str]]:
        """Read every row top to bottom as a (word, star value) pair."""
        del files  # Words never come with files.
        words = self._getlist(data, name)
        values = self._getlist(data, name + self.VALUES_SUFFIX)
        return list(itertools.zip_longest(words, values, fillvalue=""))

    @staticmethod
    def _getlist(data: Mapping[str, str], key: str) -> list[str]:
        getlist = getattr(data, "getlist", None)
        if getlist is not None:
            return list(getlist(key))
        value = data.get(key)
        if value is None:
            return []
        return [value] if isinstance(value, str) else list(value)
