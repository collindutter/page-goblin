"""Core application forms for validation and user input handling."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import BookClubPoll, User

if TYPE_CHECKING:
    from core.models import BookClub


class BookClubCreateForm(forms.Form):
    """Form for creating a new book club with configuration.

    Validates book club name and meeting frequency, ensuring that
    the frequency is a positive integer representing days between meetings.
    """

    name = forms.CharField(
        max_length=255,
        required=True,
        error_messages={
            "required": "Book club name is required.",
            "max_length": "Book club name cannot exceed 255 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "Enter book club name"}),
    )
    meeting_frequency_days = forms.IntegerField(
        min_value=1,
        required=True,
        error_messages={
            "required": "Meeting frequency is required.",
            "min_value": "Meeting frequency must be a positive number.",
            "invalid": "Meeting frequency must be a valid number.",
        },
        widget=forms.NumberInput(attrs={"placeholder": "Days between meetings"}),
    )

    def clean_name(self) -> str:
        """Validate and normalize the book club name.

        Returns:
            The cleaned book club name.

        Raises:
            ValidationError: If the name is empty after stripping whitespace.
        """
        name = self.cleaned_data["name"].strip()
        if not name:
            msg = "Book club name cannot be empty."
            raise ValidationError(msg)
        return name


class AddMemberForm(forms.Form):
    """Form for adding a member to a book club.

    Validates that the username exists in the system and returns
    the User object instead of just the username string.
    """

    username = forms.CharField(
        max_length=255,
        required=True,
        error_messages={"required": "Username is required."},
    )

    def __init__(  # type: ignore[no-untyped-def]
        self,
        *args,  # noqa: ANN002
        book_club: BookClub | None = None,
        **kwargs,  # noqa: ANN003
    ) -> None:
        """Initialize the form with optional book club context.

        Args:
            *args: Positional arguments passed to the parent Form class.
            book_club: The BookClub instance to validate membership against.
                      If provided, validates that the user is not already a member.
            **kwargs: Keyword arguments passed to the parent Form class.
        """
        super().__init__(*args, **kwargs)
        self.book_club = book_club

    def clean_username(self) -> User:
        """Validate that the username exists and return the User object.

        Returns:
            The User object for the given username.

        Raises:
            ValidationError: If username is empty, does not exist, or is already a member.
        """
        username = self.cleaned_data["username"].strip()
        if not username:
            msg = "Username cannot be empty."
            raise ValidationError(msg)

        try:
            user = User.objects.get(username=username)
        except User.DoesNotExist as exc:
            msg = f"User '{username}' does not exist."
            raise ValidationError(msg) from exc

        # Check for duplicate membership if book_club context is provided
        if self.book_club and self.book_club.is_member(user):
            msg = f"{username} is already a member of this book club."
            raise ValidationError(msg)

        return user


class ManageMemberForm(forms.Form):
    """Form for managing member privileges (grant/remove admin).

    Validates the membership UUID.
    """

    membership_id = forms.UUIDField(
        required=True,
        error_messages={"required": "Membership ID is required."},
    )


class PollCreateForm(forms.Form):
    """Form for creating a poll.

    Simplified form that only captures the basic poll information.
    Poll options are added separately after creation.
    Frontend converts the local datetime to UTC before submission.
    """

    voting_type = forms.ChoiceField(
        choices=BookClubPoll.VotingType.choices,
        required=True,
        error_messages={"required": "Voting type is required."},
        widget=forms.Select(attrs={"placeholder": "Select voting type"}),
    )
    poll_closes_at = forms.DateTimeField(
        required=False,  # Not required, we'll use poll_closes_at_utc instead
        error_messages={
            "invalid": "Please enter a valid date and time.",
        },
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        help_text='<span id="timezone-info">Time is in your local timezone</span>',
    )
    poll_closes_at_utc = forms.CharField(
        required=True,
        error_messages={
            "required": "Poll close date/time is required.",
        },
        widget=forms.HiddenInput(),
    )

    def clean_poll_closes_at_utc(self) -> datetime:
        """Parse and validate the UTC datetime string from JavaScript.

        JavaScript converts the user's local datetime to UTC before submission.
        We receive it as a string in format: "YYYY-MM-DD HH:MM:SS"

        Returns:
            The cleaned poll close datetime (timezone-aware, in UTC).

        Raises:
            ValidationError: If the datetime is invalid or not in the future.
        """
        utc_datetime_str = self.cleaned_data["poll_closes_at_utc"]

        try:
            # Parse the UTC datetime string: "YYYY-MM-DD HH:MM:SS"
            naive_utc_datetime = datetime.strptime(utc_datetime_str, "%Y-%m-%d %H:%M:%S")  # noqa: DTZ007

            # Make it timezone-aware as UTC
            utc_datetime = naive_utc_datetime.replace(tzinfo=ZoneInfo("UTC"))

        except ValueError as exc:
            msg = "Invalid datetime format."
            raise ValidationError(msg) from exc

        # Validate it's in the future
        if utc_datetime <= timezone.now():
            msg = "Poll close date must be in the future."
            raise ValidationError(msg)

        return utc_datetime


class PollOptionForm(forms.Form):
    """Form for adding a poll option (book) to an existing poll."""

    title = forms.CharField(
        max_length=500,
        required=True,
        error_messages={
            "required": "Book title is required.",
            "max_length": "Title cannot exceed 500 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "Book title"}),
    )
    author = forms.CharField(
        max_length=255,
        required=True,
        error_messages={
            "required": "Author name is required.",
            "max_length": "Author name cannot exceed 255 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "Author name"}),
    )
