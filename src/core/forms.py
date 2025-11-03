"""Core application forms for validation and user input handling."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import forms
from django.core.exceptions import ValidationError

from core.models import User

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
