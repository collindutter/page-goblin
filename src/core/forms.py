"""Core application forms for validation and user input handling."""

from __future__ import annotations

import itertools
import json
import unicodedata
import uuid as uuid_lib
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, ClassVar

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.text import normalize_newlines

if TYPE_CHECKING:
    from django.core.files.uploadedfile import UploadedFile

    from core.models import Book

from core import widgets
from core.models import (
    BYLAWS_MAX_LENGTH,
    SUGGESTION_NOTE_MAX_LENGTH,
    BookClub,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookNote,
    BookRecommendation,
    CustomRatingScaleVersion,
    RatingScaleSpec,
    User,
)
from core.utils import validate_image_file


class BookClubCreateForm(forms.Form):
    """Form for creating a new book club with configuration.

    Validates book club name.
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


class BookClubCreateAdvancedForm(BookClubCreateForm):
    """Extended form for creating a book club with advanced configuration options.

    Includes all fields from BookClubCreateForm plus optional configuration for:
    - Club picture
    - Voting permissions and poll suggester settings
    - Rotation and rating scale preferences
    """

    # General - Club Picture
    club_picture = forms.ImageField(
        required=False,
        label="Book Club Picture",
        help_text="Max 10MB, PNG/JPEG only",
        error_messages={
            "invalid_image": "Please upload a valid image file.",
        },
        widget=forms.FileInput(
            attrs={"accept": "image/png,image/jpeg", "class": "pg-file-input pg-file-input-bordered w-full"}
        ),
    )

    # Voting & Polls Configuration
    voting_permission_type = forms.ChoiceField(
        choices=BookClubConfiguration.VotingPermissionType.choices,
        required=False,
        initial=BookClubConfiguration.VotingPermissionType.FREE,
        label="Voting Permission Type",
        widget=forms.RadioSelect(),
        help_text="Choose who is eligible to vote in book polls",
    )
    voting_permission_x = forms.IntegerField(
        required=False,
        min_value=1,
        label="Books Read (X)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={"placeholder": "e.g., 2", "min": "1", "class": "pg-input pg-input-bordered w-24"}
        ),
        help_text="Number of books that must be read",
    )
    voting_permission_y = forms.IntegerField(
        required=False,
        min_value=1,
        label="Out of Last Books (Y)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={
                "placeholder": "e.g., 3",
                "min": "1",
                "class": "pg-input pg-input-bordered w-24",
            }
        ),
        help_text="Total number of recent books to consider",
    )
    poll_suggestor_type = forms.ChoiceField(
        choices=BookClubConfiguration.PollSuggesterType.choices,
        required=False,
        initial=BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED,
        label="Book Poll Suggester Type",
        widget=forms.RadioSelect(),
        help_text="Choose who can add options to book polls",
    )
    poll_suggestor_x = forms.IntegerField(
        required=False,
        min_value=1,
        label="Number of Members (X)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={
                "placeholder": "e.g., 3",
                "min": "1",
                "class": "pg-input pg-input-bordered w-24",
            }
        ),
    )
    restrict_voting_bad_standing = forms.BooleanField(
        required=False,
        label="Restrict voting for bad standing members",
        widget=forms.CheckboxInput(attrs={}),
        help_text="Prevent members in bad standing from voting in book polls",
    )
    restrict_suggesting_bad_standing = forms.BooleanField(
        required=False,
        label="Restrict suggesting for bad standing members",
        widget=forms.CheckboxInput(attrs={}),
        help_text="Prevent members in bad standing from suggesting books for book polls",
    )

    # Preferences Configuration
    rotation_enabled = forms.BooleanField(
        required=False,
        label="Enable Member Rotation",
        widget=forms.CheckboxInput(attrs={}),
        help_text="Track member rotation with an in-rotation/out-of-rotation system",
    )
    rating_scale_type = forms.ChoiceField(
        choices=BookClubConfiguration.RatingScaleType.choices,
        required=False,
        initial=BookClubConfiguration.RatingScaleType.FIVE_STAR,
        label="Rating Scale",
        widget=forms.RadioSelect(),
        help_text="Choose the rating scale members will use for book ratings",
    )

    def clean_club_picture(self) -> UploadedFile | None:
        """Validate the club picture upload.

        Returns:
            The cleaned club picture file.

        Raises:
            ValidationError: If validation fails.
        """
        file = self.cleaned_data.get("club_picture")
        if file:
            validate_image_file(file)
        return file

    def clean(self) -> dict[str, Any]:
        """Validate the voting permission and poll suggester configuration.

        Returns:
            The cleaned form data.

        Raises:
            ValidationError: If read_x_of_y type is selected but X or Y values are missing,
                           or if X is greater than Y, or if pick_x type is selected but X value is missing.
        """
        cleaned_data = super().clean()
        if cleaned_data is None:
            cleaned_data = {}

        voting_type = cleaned_data.get("voting_permission_type")
        x_value = cleaned_data.get("voting_permission_x")
        y_value = cleaned_data.get("voting_permission_y")

        if voting_type in [
            BookClubConfiguration.VotingPermissionType.READ_X_OF_Y,
            BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y,
        ]:
            if x_value is None or y_value is None:
                msg = "Both X and Y values are required for this voting permission type."
                raise ValidationError(msg)

            if x_value > y_value:
                msg = "Books read (X) cannot be greater than total books (Y)."
                raise ValidationError(msg)

        poll_suggestor_type = cleaned_data.get("poll_suggestor_type")
        poll_suggestor_x_value = cleaned_data.get("poll_suggestor_x")

        if poll_suggestor_type == BookClubConfiguration.PollSuggesterType.PICK_X and poll_suggestor_x_value is None:
            msg = "Number of members (X) is required for 'Pick X Members' book poll suggester type."
            raise ValidationError(msg)

        return cleaned_data


class BookClubMetadataForm(forms.Form):
    """Form for updating book club metadata settings.

    Validates book club name changes.
    """

    name = forms.CharField(
        max_length=255,
        required=True,
        label="Book Club Name",
        error_messages={
            "required": "Book club name is required.",
            "max_length": "Book club name cannot exceed 255 characters.",
        },
        widget=forms.TextInput(attrs={"class": "pg-input pg-input-bordered w-full"}),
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


class BookClubBylawsForm(forms.Form):
    """Form for updating a book club's freeform bylaws."""

    bylaws = forms.CharField(
        required=False,
        max_length=BYLAWS_MAX_LENGTH,
        label="Bylaws",
        error_messages={
            "max_length": f"Bylaws cannot exceed {BYLAWS_MAX_LENGTH:,} characters.",
        },
        widget=forms.Textarea(
            attrs={
                "rows": 8,
                "placeholder": "e.g. Finish the book before the meeting. No spoilers in the group chat.",
            }
        ),
        help_text="You can use Markdown: **bold**, *italics*, lists starting with - or 1., and [links](https://…).",
    )

    def clean_bylaws(self) -> str:
        """Normalize line endings so the saved text matches what members see.

        Returns:
            The bylaws with Unix line endings and no surrounding whitespace.
        """
        return normalize_newlines(self.cleaned_data["bylaws"]).strip()


class BookClubPictureForm(forms.Form):
    """Form for updating book club picture.

    Validates picture uploads and supports removal.
    """

    club_picture = forms.ImageField(
        required=False,
        label="Book Club Picture",
        help_text="Max 10MB, PNG/JPEG only",
        error_messages={
            "invalid_image": "Please upload a valid image file.",
        },
        widget=forms.FileInput(
            attrs={
                "accept": "image/png,image/jpeg",
                "class": "pg-file-input pg-file-input-bordered w-full",
                # Datastar's @post({contentType: 'form'}) patches the DOM instead of
                # reloading the page, so this <input type="file"> survives a submit and
                # keeps its selected file. Without this, a later, unrelated submit of the
                # same form would silently re-send (and re-upload) a stale selection. See
                # issue #209.
                "data-on:datastar-fetch": (
                    "evt.detail.type === 'finished' && evt.detail.el === el.closest('form') && (el.value = '')"
                ),
            }
        ),
    )
    remove_club_picture = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "pg-checkbox pg-checkbox-primary"}),
        label="Remove current club picture",
    )

    def clean_club_picture(self) -> UploadedFile | None:
        """Validate the club picture upload.

        Returns:
            The cleaned club picture file.

        Raises:
            ValidationError: If validation fails.
        """
        file = self.cleaned_data.get("club_picture")
        if file:
            validate_image_file(file)
        return file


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
        # Prevent auto-focus when navigating to #members fragment
        self.fields["username"].widget.attrs["tabindex"] = "-1"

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


class JoinBookClubForm(forms.Form):
    """Form for joining a book club via shortcode.

    Validates that the shortcode is properly formatted and exists.
    """

    shortcode = forms.CharField(
        max_length=6,
        min_length=6,
        required=True,
        error_messages={
            "required": "Join code is required.",
            "max_length": "Join code must be exactly 6 characters.",
            "min_length": "Join code must be exactly 6 characters.",
        },
        widget=forms.TextInput(
            attrs={
                "placeholder": "ABC123",
                "class": "pg-input pg-input-sm pg-input-bordered w-full font-mono uppercase",
                "maxlength": "6",
                "pattern": "[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{6}",
            }
        ),
    )

    def clean_shortcode(self) -> str:
        """Validate and normalize the shortcode.

        Returns:
            The cleaned and uppercased shortcode.

        Raises:
            ValidationError: If the shortcode is invalid or doesn't exist.
        """
        shortcode = self.cleaned_data["shortcode"].strip().upper()

        # Validate length after stripping
        if len(shortcode) != BookClub.SHORTCODE_LENGTH:
            msg = f"Join code must be exactly {BookClub.SHORTCODE_LENGTH} characters."
            raise ValidationError(msg)

        # Validate characters are from the allowed charset
        if not all(char in BookClub.SHORTCODE_CHARSET for char in shortcode):
            msg = "Join code contains invalid characters."
            raise ValidationError(msg)

        # Check if book club exists with this shortcode
        if not BookClub.objects.filter(shortcode=shortcode).exists():
            msg = "Invalid join code. Please check and try again."
            raise ValidationError(msg)

        return shortcode


class ManageMemberForm(forms.Form):
    """Form for managing member privileges (grant/remove admin).

    Validates the membership UUID.
    """

    membership_id = forms.UUIDField(
        required=True,
        error_messages={"required": "Membership ID is required."},
    )


class UpdateMemberStatusForm(forms.Form):
    """Form for updating member status.

    Validates the status choice.
    """

    status = forms.CharField(
        required=True,
        error_messages={"required": "Status is required."},
    )

    def clean_status(self) -> str:
        """Validate that status is a valid choice.

        Returns:
            The cleaned status value.

        Raises:
            ValidationError: If status is not a valid choice.
        """
        status = self.cleaned_data["status"]
        valid_statuses = dict(BookClubMembership.Status.choices)

        if status not in valid_statuses:
            msg = f"Invalid status. Must be one of: {', '.join(valid_statuses.keys())}"
            raise forms.ValidationError(msg)

        return status


class PollCreateForm(forms.Form):
    """Form for creating a poll.

    Simplified form that only captures the basic poll information.
    Poll options are added separately after creation.
    """

    title = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Poll title"}),
    )
    voting_type = forms.ChoiceField(
        choices=BookClubPoll.VotingType.choices,
        required=True,
        error_messages={"required": "Voting type is required."},
        widget=widgets.VotingTypeSelectWidget(attrs={"placeholder": "Select voting type"}),
    )
    poll_opens_at = forms.DateTimeField(
        required=True,
        label="Suggestions Close At",
        error_messages={
            "required": "Poll open date/time is required.",
            "invalid": "Please enter a valid date and time.",
        },
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        help_text="Suggestions end and voting starts at this time",
    )
    poll_closes_at = forms.DateTimeField(
        required=True,
        label="Voting Closes At",
        error_messages={
            "required": "Poll close date/time is required.",
            "invalid": "Please enter a valid date and time.",
        },
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        help_text="Voting ends at this time",
    )

    def clean_poll_opens_at(self) -> datetime:
        """Validate that the poll open datetime is in the future.

        The datetime-local input sends naive datetime in the user's local timezone.

        Returns:
            The cleaned poll open datetime (timezone-aware).

        Raises:
            ValidationError: If the datetime is not in the future.
        """
        poll_opens_at = self.cleaned_data["poll_opens_at"]

        # Make the datetime timezone-aware in the user's current timezone if it's naive
        if timezone.is_naive(poll_opens_at):
            poll_opens_at = timezone.make_aware(poll_opens_at, timezone=timezone.get_current_timezone())

        # Validate it's in the future
        if poll_opens_at <= timezone.now():
            msg = "Book poll open date must be in the future."
            raise ValidationError(msg)

        return poll_opens_at

    def clean_poll_closes_at(self) -> datetime:
        """Validate that the poll close datetime is in the future.

        The datetime-local input sends naive datetime in the user's local timezone.

        Returns:
            The cleaned poll close datetime (timezone-aware).

        Raises:
            ValidationError: If the datetime is not in the future.
        """
        poll_closes_at = self.cleaned_data["poll_closes_at"]

        # Make the datetime timezone-aware in the user's current timezone if it's naive
        if timezone.is_naive(poll_closes_at):
            poll_closes_at = timezone.make_aware(poll_closes_at, timezone=timezone.get_current_timezone())

        # Validate it's in the future
        if poll_closes_at <= timezone.now():
            msg = "Book poll close date must be in the future."
            raise ValidationError(msg)

        return poll_closes_at

    def clean(self) -> dict[str, Any] | None:
        """Validate that poll_opens_at is before poll_closes_at.

        Returns:
            The cleaned data dictionary.

        Raises:
            ValidationError: If poll_opens_at is not before poll_closes_at.
        """
        cleaned_data = super().clean()
        if not cleaned_data:
            return cleaned_data

        poll_opens_at = cleaned_data.get("poll_opens_at")
        poll_closes_at = cleaned_data.get("poll_closes_at")

        if poll_opens_at and poll_closes_at and poll_opens_at >= poll_closes_at:
            msg = "Book poll open time must be before book poll close time."
            raise ValidationError(msg)

        return cleaned_data


class PollUpdateTimesForm(forms.Form):
    """Form for updating a poll's suggestion deadline and closing times.

    Allows admins to modify when an active poll's suggestion phase ends and when voting closes.
    """

    poll_opens_at = forms.DateTimeField(
        required=True,
        label="Suggestions Close At",
        error_messages={
            "required": "Book poll open date/time is required.",
            "invalid": "Please enter a valid date and time.",
        },
        widget=forms.DateTimeInput(
            attrs={
                "type": "datetime-local",
            }
        ),
        help_text="Suggestions end and voting starts at this time",
    )
    poll_closes_at = forms.DateTimeField(
        required=True,
        label="Voting Closes At",
        error_messages={
            "required": "Book poll close date/time is required.",
            "invalid": "Please enter a valid date and time.",
        },
        widget=forms.DateTimeInput(
            attrs={
                "type": "datetime-local",
            }
        ),
        help_text="Voting ends at this time",
    )

    def clean_poll_opens_at(self) -> datetime:
        """Validate that the poll open datetime is in the future.

        The datetime-local input sends naive datetime in the user's local timezone.

        Returns:
            The cleaned poll open datetime (timezone-aware).

        Raises:
            ValidationError: If the datetime is not in the future.
        """
        poll_opens_at = self.cleaned_data["poll_opens_at"]

        # Make the datetime timezone-aware in the user's current timezone if it's naive
        if timezone.is_naive(poll_opens_at):
            poll_opens_at = timezone.make_aware(poll_opens_at, timezone=timezone.get_current_timezone())

        # Validate it's in the future
        if poll_opens_at <= timezone.now():
            msg = "Book poll open date must be in the future."
            raise ValidationError(msg)

        return poll_opens_at

    def clean_poll_closes_at(self) -> datetime:
        """Validate that the poll close datetime is in the future.

        The datetime-local input sends naive datetime in the user's local timezone.

        Returns:
            The cleaned poll close datetime (timezone-aware).

        Raises:
            ValidationError: If the datetime is not in the future.
        """
        poll_closes_at = self.cleaned_data["poll_closes_at"]

        # Make the datetime timezone-aware in the user's current timezone if it's naive
        if timezone.is_naive(poll_closes_at):
            poll_closes_at = timezone.make_aware(poll_closes_at, timezone=timezone.get_current_timezone())

        # Validate it's in the future
        if poll_closes_at <= timezone.now():
            msg = "Book poll close date must be in the future."
            raise ValidationError(msg)

        return poll_closes_at

    def clean(self) -> dict[str, Any] | None:
        """Validate that poll_opens_at is before poll_closes_at.

        Returns:
            The cleaned data dictionary.

        Raises:
            ValidationError: If poll_opens_at is not before poll_closes_at.
        """
        cleaned_data = super().clean()
        if not cleaned_data:
            return cleaned_data

        poll_opens_at = cleaned_data.get("poll_opens_at")
        poll_closes_at = cleaned_data.get("poll_closes_at")

        if poll_opens_at and poll_closes_at and poll_opens_at >= poll_closes_at:
            msg = "Book poll open time must be before book poll close time."
            raise ValidationError(msg)

        return cleaned_data


# Keep old name for backwards compatibility
PollUpdateClosingTimeForm = PollUpdateTimesForm


class PollOptionForm(forms.Form):
    """Form for adding a poll option (book) to an existing poll."""

    title = forms.CharField(
        max_length=500,
        required=True,
        error_messages={
            "required": "Book title is required.",
            "max_length": "Title cannot exceed 500 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "Book title", "data-bind:book-title": ""}),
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
    url = forms.URLField(
        max_length=500,
        required=False,
        error_messages={
            "invalid": "Please enter a valid URL.",
            "max_length": "URL cannot exceed 500 characters.",
        },
        widget=forms.URLInput(attrs={"placeholder": "Book URL (optional)"}),
        help_text=(
            "<a data-attr:href=\"'https://www.goodreads.com/search?q=' + encodeURIComponent($bookTitle || '')\" "
            'target="_blank" rel="noopener noreferrer" class="pg-link pg-link-primary" '
            "data-text=\"$bookTitle ? `Search for \\'${$bookTitle}\\' on Goodreads` : 'Search on Goodreads'\"></a>"
        ),
    )

    note = forms.CharField(
        max_length=SUGGESTION_NOTE_MAX_LENGTH,
        required=False,
        label="Why this book? (optional)",
        error_messages={
            "max_length": f"Keep your note to {SUGGESTION_NOTE_MAX_LENGTH} characters or fewer.",
        },
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": str(SUGGESTION_NOTE_MAX_LENGTH),
                "placeholder": "A line or two on why you picked it",
            }
        ),
        help_text=f"Voters see this next to your suggestion. Up to {SUGGESTION_NOTE_MAX_LENGTH} characters.",
    )

    # Open Library metadata fields (hidden, populated by autocomplete)
    open_library_key = forms.CharField(max_length=50, required=False, widget=forms.HiddenInput())
    cover_id = forms.IntegerField(required=False, widget=forms.HiddenInput())
    page_count = forms.IntegerField(required=False, widget=forms.HiddenInput())
    first_publish_year = forms.IntegerField(required=False, widget=forms.HiddenInput())


class PollOptionEditForm(forms.Form):
    """Form for editing an existing poll option (book).

    Only allows editing if the option has not received any votes.
    """

    title = forms.CharField(
        max_length=500,
        required=True,
        error_messages={
            "required": "Book title is required.",
            "max_length": "Title cannot exceed 500 characters.",
        },
        widget=forms.TextInput(
            attrs={"placeholder": "Book title", "class": "pg-input pg-input-sm pg-input-bordered w-full"}
        ),
    )
    author = forms.CharField(
        max_length=255,
        required=True,
        error_messages={
            "required": "Author name is required.",
            "max_length": "Author name cannot exceed 255 characters.",
        },
        widget=forms.TextInput(
            attrs={"placeholder": "Author name", "class": "pg-input pg-input-sm pg-input-bordered w-full"}
        ),
    )
    url = forms.URLField(
        max_length=500,
        required=False,
        error_messages={
            "invalid": "Please enter a valid URL.",
            "max_length": "URL cannot exceed 500 characters.",
        },
        widget=forms.URLInput(
            attrs={"placeholder": "Book URL (optional)", "class": "pg-input pg-input-sm pg-input-bordered w-full"}
        ),
    )

    note = forms.CharField(
        max_length=SUGGESTION_NOTE_MAX_LENGTH,
        required=False,
        label="Why this book? (optional)",
        error_messages={
            "max_length": f"Keep your note to {SUGGESTION_NOTE_MAX_LENGTH} characters or fewer.",
        },
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": str(SUGGESTION_NOTE_MAX_LENGTH),
                "placeholder": "A line or two on why you picked it",
                "class": "w-full",
            }
        ),
        help_text=f"Voters see this next to your suggestion. Up to {SUGGESTION_NOTE_MAX_LENGTH} characters.",
    )


class BookForm(forms.Form):
    """Form for adding a book directly to the club library.

    Validates that the book title doesn't already exist in the club's library.
    """

    def __init__(self, *args: object, book_club: BookClub | None = None, **kwargs: object) -> None:
        """Initialize form with optional book club for duplicate checking.

        Args:
            book_club: The book club to check for duplicate books.
            *args: Variable length argument list.
            **kwargs: Arbitrary keyword arguments.
        """
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.book_club = book_club

    def clean_title(self) -> str:
        """Validate title and check for duplicates within the book club.

        Returns:
            The cleaned title.

        Raises:
            ValidationError: If a book with this title already exists in the club.
        """
        title = self.cleaned_data["title"].strip()

        if self.book_club:
            existing_books = self.book_club.get_all_books().filter(title__iexact=title)
            if existing_books.exists():
                msg = (
                    f"A book titled '{title}' already exists in this club. "
                    "If you want to set it as the current book, use the Organize tab."
                )
                raise ValidationError(msg)

        return title

    title = forms.CharField(
        max_length=500,
        required=True,
        error_messages={
            "required": "Book title is required.",
            "max_length": "Title cannot exceed 500 characters.",
        },
        widget=forms.TextInput(
            attrs={
                "placeholder": "Book title",
                "class": "pg-input pg-input-bordered w-full",
                "data-bind:book-title": "",
            },
        ),
    )
    author = forms.CharField(
        max_length=255,
        required=True,
        error_messages={
            "required": "Author name is required.",
            "max_length": "Author name cannot exceed 255 characters.",
        },
        widget=forms.TextInput(
            attrs={
                "placeholder": "Author name",
                "class": "pg-input pg-input-bordered w-full",
            },
        ),
    )
    url = forms.URLField(
        max_length=500,
        required=False,
        error_messages={
            "invalid": "Please enter a valid URL.",
            "max_length": "URL cannot exceed 500 characters.",
        },
        widget=forms.URLInput(
            attrs={
                "placeholder": "Book URL (optional)",
                "class": "pg-input pg-input-bordered w-full",
            },
        ),
        help_text=(
            "<a data-attr:href=\"'https://www.goodreads.com/search?q=' + encodeURIComponent($bookTitle || '')\" "
            'target="_blank" rel="noopener noreferrer" class="pg-link pg-link-primary" '
            "data-text=\"$bookTitle ? `Search for \\'${$bookTitle}\\' on Goodreads` : 'Search on Goodreads'\"></a>"
        ),
    )

    # Open Library metadata fields (hidden, populated by autocomplete)
    open_library_key = forms.CharField(max_length=50, required=False, widget=forms.HiddenInput())
    cover_id = forms.IntegerField(required=False, widget=forms.HiddenInput())
    page_count = forms.IntegerField(required=False, widget=forms.HiddenInput())
    first_publish_year = forms.IntegerField(required=False, widget=forms.HiddenInput())


class BookRecommendationForm(BookForm):
    """Form for recommending a book to readers who liked a club book.

    Uses the same book fields as BookForm (filled by the Open Library search or by hand),
    plus an optional short reason. Instead of checking the club library for duplicates,
    it stops a member from recommending the same title twice for the same club book.
    """

    def __init__(
        self,
        *args: object,
        book_club: BookClub | None = None,
        source_book: Book | None = None,
        user: User | None = None,
        **kwargs: object,
    ) -> None:
        """Initialize the form with the club book and member it is for.

        Args:
            book_club: The club the recommendation belongs to.
            source_book: The club book it is based on.
            user: The member making the recommendation.
            *args: Variable length argument list.
            **kwargs: Arbitrary keyword arguments.
        """
        super().__init__(*args, book_club=book_club, **kwargs)
        self.source_book = source_book
        self.user = user

    reason = forms.CharField(
        max_length=BookRecommendation.REASON_MAX_LENGTH,
        required=False,
        label="Why? (optional)",
        error_messages={
            "max_length": f"Keep the reason under {BookRecommendation.REASON_MAX_LENGTH} characters.",
        },
        widget=forms.TextInput(
            attrs={
                "placeholder": "Same slow-burn mystery, but funnier",
                "class": "pg-input pg-input-bordered w-full",
                "maxlength": BookRecommendation.REASON_MAX_LENGTH,
            },
        ),
    )

    def clean_title(self) -> str:
        """Validate the title and stop repeat recommendations.

        Returns:
            The cleaned title.

        Raises:
            ValidationError: If the title is the club book itself, or the member already
                recommended a book with this title for it.
        """
        title = self.cleaned_data["title"].strip()
        if self.source_book and title.casefold() == self.source_book.title.casefold():
            msg = "Pick a different book than the one you're recommending from."
            raise ValidationError(msg)
        if (
            self.book_club
            and self.source_book
            and self.user
            and BookRecommendation.objects.filter(
                book_club=self.book_club,
                source_book=self.source_book,
                recommended_by_user=self.user,
                recommended_book__title__iexact=title,
            ).exists()
        ):
            msg = f"You already recommended '{title}' for this book."
            raise ValidationError(msg)
        return title


class MeetingForm(forms.Form):
    """Form for creating a meeting directly (without proposal)."""

    book = forms.ModelChoiceField(
        queryset=None,  # Set in __init__
        required=True,
        error_messages={
            "required": "Please select a book for this meeting.",
        },
        widget=forms.Select(
            attrs={
                "class": "pg-select pg-select-bordered w-full",
            }
        ),
        empty_label="Select a book",
    )
    meeting_at = forms.DateTimeField(
        required=True,
        error_messages={
            "required": "Meeting date and time is required.",
            "invalid": "Please enter a valid date and time.",
        },
        widget=forms.DateTimeInput(
            attrs={
                "type": "datetime-local",
                "class": "pg-input pg-input-bordered w-full",
            }
        ),
    )
    meeting_location = forms.CharField(
        max_length=500,
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Meeting location (optional)",
                "class": "pg-input pg-input-bordered w-full",
            }
        ),
    )

    def __init__(self, book_club: BookClub, *args: object, **kwargs: object) -> None:
        """Initialize form with book queryset filtered to club's books."""
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.book_club = book_club

        # Get all books associated with this club
        self.fields["book"].queryset = book_club.get_all_books()

        # Set initial value to current book if exists
        if book_club.current_book:
            self.fields["book"].initial = book_club.current_book

    def clean_meeting_at(self) -> datetime:
        """Validate meeting is in the future."""
        meeting_at = self.cleaned_data["meeting_at"]
        if meeting_at <= timezone.now():
            msg = "Meeting must be scheduled in the future."
            raise forms.ValidationError(msg)
        return meeting_at


class MeetingEditForm(MeetingForm):
    """Form for editing an existing meeting.

    Relaxes the future-time validation to allow editing imminent meetings
    (e.g., changing location for a meeting happening soon).
    """

    def clean_meeting_at(self) -> datetime:
        """Allow any valid datetime when editing."""
        return self.cleaned_data["meeting_at"]


class BookNoteForm(forms.Form):
    """A member's private notes on a club book. Blank text clears the notes."""

    body = forms.CharField(
        max_length=BookNote.MAX_LENGTH,
        required=False,
        strip=False,
        label="My notes",
        widget=forms.Textarea(
            attrs={
                "rows": 6,
                "placeholder": "Things you want to bring up, questions, favorite lines...",
            }
        ),
    )


class MeetingPlaceRatingForm(forms.Form):
    """Form for rating a past meeting's location with 1 to 5 whole stars."""

    rating = forms.TypedChoiceField(
        choices=[(stars, stars) for stars in range(1, 6)],
        coerce=int,
        error_messages={
            "required": "Pick 1 to 5 stars.",
            "invalid_choice": "Pick 1 to 5 stars.",
        },
    )


class VoteForm(forms.Form):
    """Form for voting on a poll.

    Handles both standard and ranked-choice voting. For standard voting,
    expects a single option. For ranked-choice, expects all options ranked.
    """

    # This field will be dynamically populated based on poll type
    # For standard: single choice field
    # For ranked-choice: hidden field with JSON data

    def __init__(  # type: ignore[no-untyped-def]
        self,
        *args,  # noqa: ANN002
        poll: BookClubPoll | None = None,
        user: User | None = None,
        **kwargs,  # noqa: ANN003
    ) -> None:
        """Initialize the form with poll context.

        Args:
            *args: Positional arguments passed to the parent Form class.
            poll: The poll being voted on.
            user: The user casting the vote.
            **kwargs: Keyword arguments passed to the parent Form class.
        """
        super().__init__(*args, **kwargs)
        self.poll = poll
        self.user = user

        if poll:
            # Get all options for this poll
            options = poll.options.all()

            if poll.voting_type == BookClubPoll.VotingType.STANDARD:
                # For standard voting, use a radio select
                self.fields["option"] = forms.ModelChoiceField(
                    queryset=options,
                    widget=forms.RadioSelect,
                    required=True,
                    error_messages={"required": "Please select an option."},
                )
            else:
                # For ranked-choice, we'll use a hidden field to store the ranked order
                # The frontend will handle drag-and-drop and populate this field
                self.fields["ranked_options"] = forms.CharField(
                    widget=forms.HiddenInput,
                    required=True,
                    error_messages={"required": "Please rank all options."},
                )

    def clean(self) -> dict[str, Any]:
        """Validate the vote.

        Returns:
            The cleaned form data.

        Raises:
            ValidationError: If the poll is closed, user has already voted,
                           or the vote data is invalid.
        """
        cleaned_data = super().clean()
        if cleaned_data is None:
            cleaned_data = {}

        if not self.poll or not self.user:
            msg = "Poll and user are required."
            raise ValidationError(msg)

        # Check if poll is active
        if not self.poll.is_active():
            msg = "This poll is closed and no longer accepting votes."
            raise ValidationError(msg)

        return cleaned_data

    def clean_ranked_options(self) -> dict[uuid_lib.UUID, int]:
        """Validate and parse ranked options for ranked-choice voting.

        Returns:
            Dictionary mapping option UUIDs to ranks.

        Raises:
            ValidationError: If the ranked options data is invalid.
        """
        ranked_data = self.cleaned_data.get("ranked_options", "")

        try:
            # Expecting format: [{"option_id": "uuid", "rank": 1}, ...]
            ranked_list = json.loads(ranked_data)
        except json.JSONDecodeError as exc:
            msg = "Invalid ranked options format."
            raise ValidationError(msg) from exc

        if not isinstance(ranked_list, list):
            msg = "Ranked options must be a list."
            raise ValidationError(msg)

        # Convert to dict mapping UUID to rank
        option_ranks = {}
        for item in ranked_list:
            try:
                option_id = uuid_lib.UUID(item["option_id"])
                rank = int(item["rank"])
                option_ranks[option_id] = rank
            except (KeyError, ValueError, TypeError) as exc:
                msg = "Invalid option rank data."
                raise ValidationError(msg) from exc

        # Validate all poll options are included
        if self.poll:
            poll_option_ids = set(self.poll.options.values_list("id", flat=True))
            if set(option_ranks.keys()) != poll_option_ids:
                msg = "All options must be ranked."
                raise ValidationError(msg)

            # Validate ranks are sequential (1, 2, 3, ...)
            expected_ranks = set(range(1, len(poll_option_ids) + 1))
            actual_ranks = set(option_ranks.values())
            if actual_ranks != expected_ranks:
                msg = "Ranks must be sequential starting from 1."
                raise ValidationError(msg)

        return option_ranks

    def get_option_ranks(self) -> dict[uuid_lib.UUID, int]:
        """Get the option ranks from the form data.

        For standard voting, returns {option_id: 1}.
        For ranked-choice, returns the full ranking dictionary.

        Returns:
            Dictionary mapping option UUIDs to their ranks.
        """
        if self.poll and self.poll.voting_type == BookClubPoll.VotingType.STANDARD:
            option: BookClubPollOption = self.cleaned_data["option"]
            return {option.id: 1}
        return self.cleaned_data.get("ranked_options", {})


class MultiDatePickerWidget(forms.TextInput):
    """Widget for flatpickr multi-date picker."""

    def __init__(self, attrs: dict[str, str] | None = None) -> None:
        """Initialize widget with default attributes.

        Args:
            attrs: Optional dictionary of HTML attributes.
        """
        default_attrs = {
            "class": "pg-input pg-input-bordered w-full",
            "placeholder": "Select dates...",
        }
        if attrs:
            default_attrs.update(attrs)
        super().__init__(attrs=default_attrs)


class MultiDateField(forms.Field):
    """Form field for multiple date selection."""

    widget = MultiDatePickerWidget

    def to_python(self, value: str | list[str] | None) -> list[str]:
        """Convert string to list of date strings.

        Args:
            value: Comma-separated date string or list of dates.

        Returns:
            List of date strings in YYYY-MM-DD format.

        Raises:
            ValidationError: If date format is invalid.
        """
        if not value:
            return []

        if isinstance(value, list):
            return value

        dates = [d.strip() for d in value.split(",") if d.strip()]
        validated_dates = []
        try:
            for date_str in dates:
                date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()  # noqa: DTZ007
                validated_dates.append(date_obj.isoformat())
        except (ValueError, AttributeError) as e:
            msg = "Invalid date format"
            raise ValidationError(msg) from e
        else:
            return validated_dates

    def prepare_value(self, value: list[str] | str | None) -> str | None:
        """Convert list to comma-separated string for display.

        Args:
            value: List of date strings.

        Returns:
            Comma-separated string of dates in YYYY-MM-DD format for flatpickr.
        """
        if isinstance(value, list):
            # Return YYYY-MM-DD format for flatpickr compatibility
            return ", ".join(value)
        return value


class MeetingProposalForm(forms.Form):
    """Form for creating a meeting proposal with date/time range for availability.

    Validates that:
    - Date range is valid (end >= start, start is today or future)
    - Time range is valid (end > start)
    - All fields meet requirements
    """

    title = forms.CharField(
        max_length=255,
        required=True,
        error_messages={
            "required": "Meeting title is required.",
            "max_length": "Title cannot exceed 255 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "e.g., Next Book Discussion"}),
    )
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"placeholder": "Optional meeting description", "rows": 3}),
    )
    selected_dates = MultiDateField(
        required=True,
        error_messages={
            "required": "At least one date is required.",
            "invalid": "Please select valid dates.",
        },
        help_text="Select dates when members can indicate availability",
    )
    # Generate hourly time choices from 12:00 AM to 11:00 PM
    TIME_CHOICES: ClassVar = [
        ("00:00:00", "12:00 AM"),
        ("01:00:00", "1:00 AM"),
        ("02:00:00", "2:00 AM"),
        ("03:00:00", "3:00 AM"),
        ("04:00:00", "4:00 AM"),
        ("05:00:00", "5:00 AM"),
        ("06:00:00", "6:00 AM"),
        ("07:00:00", "7:00 AM"),
        ("08:00:00", "8:00 AM"),
        ("09:00:00", "9:00 AM"),
        ("10:00:00", "10:00 AM"),
        ("11:00:00", "11:00 AM"),
        ("12:00:00", "12:00 PM"),
        ("13:00:00", "1:00 PM"),
        ("14:00:00", "2:00 PM"),
        ("15:00:00", "3:00 PM"),
        ("16:00:00", "4:00 PM"),
        ("17:00:00", "5:00 PM"),
        ("18:00:00", "6:00 PM"),
        ("19:00:00", "7:00 PM"),
        ("20:00:00", "8:00 PM"),
        ("21:00:00", "9:00 PM"),
        ("22:00:00", "10:00 PM"),
        ("23:00:00", "11:00 PM"),
    ]
    time_start = forms.TimeField(
        required=True,
        initial="19:00:00",
        error_messages={
            "required": "Start time is required.",
            "invalid": "Please enter a valid time.",
        },
        widget=forms.Select(choices=TIME_CHOICES),
        help_text="Earliest time each day",
    )
    time_end = forms.TimeField(
        required=True,
        initial="21:00:00",
        error_messages={
            "required": "End time is required.",
            "invalid": "Please enter a valid time.",
        },
        widget=forms.Select(choices=TIME_CHOICES),
        help_text="Latest time each day",
    )
    closes_at = forms.DateTimeField(
        required=True,
        error_messages={
            "required": "Response deadline is required.",
            "invalid": "Please enter a valid date and time.",
        },
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        help_text="When availability responses close",
    )

    def __init__(  # type: ignore[no-untyped-def]
        self,
        book_club: BookClub | None = None,
        *args,  # noqa: ANN002
        **kwargs,  # noqa: ANN003
    ) -> None:
        """Initialize form and store book club for validation.

        Args:
            book_club: The book club to validate against (for max_meeting_proposal_dates).
            *args: Positional arguments passed to parent form.
            **kwargs: Keyword arguments passed to parent form.
        """
        super().__init__(*args, **kwargs)
        self.book_club = book_club

    def clean_title(self) -> str:
        """Validate and normalize the meeting title.

        Returns:
            The cleaned meeting title.

        Raises:
            ValidationError: If the title is empty after stripping whitespace.
        """
        title = self.cleaned_data["title"].strip()
        if not title:
            msg = "Meeting title cannot be empty."
            raise ValidationError(msg)
        return title

    def clean_selected_dates(self) -> list[str]:
        """Validate that all selected dates are today or in the future.

        Returns:
            The cleaned selected dates list.

        Raises:
            ValidationError: If any date is in the past.
        """
        selected_dates = self.cleaned_data["selected_dates"]
        today = timezone.now().date()

        for date_str in selected_dates:
            date_obj = datetime.strptime(date_str, "%Y-%m-%d").date()  # noqa: DTZ007
            if date_obj < today:
                msg = "All selected dates must be today or in the future."
                raise ValidationError(msg)

        return selected_dates

    def clean_closes_at(self) -> datetime:
        """Validate that the response deadline is in the future.

        Returns:
            The cleaned closes_at datetime.

        Raises:
            ValidationError: If the deadline is in the past.
        """
        closes_at = self.cleaned_data["closes_at"]
        now = timezone.now()

        if closes_at <= now:
            msg = "Response deadline must be in the future."
            raise ValidationError(msg)

        return closes_at

    def clean(self) -> dict[str, Any]:
        """Validate the selected dates and time ranges.

        Returns:
            The cleaned form data.

        Raises:
            ValidationError: If dates or time ranges are invalid.
        """
        cleaned_data = super().clean()
        if cleaned_data is None:
            cleaned_data = {}

        selected_dates = cleaned_data.get("selected_dates")
        time_start = cleaned_data.get("time_start")
        time_end = cleaned_data.get("time_end")

        # Validate dates exist
        if not selected_dates:
            msg = "At least one date must be selected."
            raise ValidationError(msg)

        # Get max dates from club configuration
        if hasattr(self, "book_club") and self.book_club:
            config = self.book_club.get_configuration()
            max_dates = config.max_meeting_proposal_dates if config else 30
        else:
            max_dates = 30

        # Validate date count
        if len(selected_dates) > max_dates:
            msg = f"Cannot select more than {max_dates} dates."
            raise ValidationError(msg)

        # Validate time range
        if time_start and time_end and time_end <= time_start:
            msg = "End time must be after the start time."
            raise ValidationError(msg)

        return cleaned_data


class MeetingProposalEditForm(MeetingProposalForm):
    """Form for editing an existing meeting proposal.

    Inherits validation from MeetingProposalForm but removes date constraints
    to allow editing existing proposals that may have dates in the past.

    Validates that:
    - Selected dates are valid
    - Time range is valid (end > start)
    - closes_at is in the future
    - All fields meet requirements
    """

    def clean_selected_dates(self) -> list[str]:
        """Validate selected dates without requiring them to be in the future.

        Returns:
            The cleaned selected dates list.
        """
        # No future date validation for editing - just return the dates
        return self.cleaned_data["selected_dates"]


class MarkBookReadForm(forms.Form):
    """Form for marking a book as read.

    This form has no visible fields - it's used for CSRF protection
    and to provide a consistent form interface.
    """


class RateBookForm(forms.Form):
    """Form for rating a book on a scale of 0.5 to 5.0.

    Validates that the rating is within the valid range and has
    at most one decimal place. Uses a 5-star rating widget with
    half-star support.
    """

    rating = forms.DecimalField(
        max_digits=2,
        decimal_places=1,
        min_value=0.5,
        max_value=5.0,
        required=True,
        error_messages={
            "required": "Rating is required.",
            "min_value": "Rating must be at least 0.5.",
            "max_value": "Rating cannot exceed 5.0.",
            "invalid": "Please enter a valid rating (e.g., 3.5).",
        },
        widget=widgets.StarRatingWidget(),
    )


class TenPointRateBookForm(forms.Form):
    """Form for rating a book on a scale of 0 to 10.

    Validates that the rating is within the valid range and has
    at most one decimal place. Uses a numeric input widget.
    """

    rating = forms.DecimalField(
        max_digits=3,
        decimal_places=1,
        min_value=0,
        max_value=10.0,
        required=True,
        error_messages={
            "required": "Rating is required.",
            "min_value": "Rating must be at least 0.",
            "max_value": "Rating cannot exceed 10.",
            "invalid": "Please enter a valid rating (e.g., 7.5).",
        },
        widget=widgets.NumericRatingWidget(),
    )


class CurrentBookProgressForm(forms.Form):
    """Form for updating reading progress for the current book (0-100%)."""

    progress = forms.IntegerField(
        min_value=0,
        max_value=100,
        required=False,
        error_messages={
            "min_value": "Progress must be at least 0.",
            "max_value": "Progress cannot exceed 100.",
            "invalid": "Please enter a valid progress value.",
        },
        widget=widgets.ProgressSliderWidget(),
    )


def word_rating_form_class(words: list[str], *, required: bool) -> type[forms.Form]:
    """Build a rating form whose choices are a member's own words, worst first.

    The submitted value is the word's number from 1, which is what the rating stores.

    Args:
        words: The member's words from worst to best.
        required: Whether a rating must be picked.

    Returns:
        A form class with a single "rating" field.
    """
    field = forms.TypedChoiceField(
        choices=[(str(number), word) for number, word in enumerate(words, 1)],
        coerce=int,
        empty_value=None,
        required=required,
        error_messages={
            "required": "Rating is required.",
            "invalid_choice": "Please pick one of your words.",
        },
        widget=widgets.WordRatingWidget(words),
    )
    return type("WordRatingForm", (forms.Form,), {"rating": field})


def get_rating_form_class(rating_scale_type: str | RatingScaleSpec) -> type[forms.Form]:
    """Return appropriate rating form class based on scale type.

    Args:
        rating_scale_type: The rating scale type from BookClubConfiguration, or a member's scale.

    Returns:
        The appropriate form class for the rating scale.
    """
    if isinstance(rating_scale_type, RatingScaleSpec):
        if rating_scale_type.is_custom:
            return word_rating_form_class(rating_scale_type.words, required=True)
        rating_scale_type = rating_scale_type.kind
    if rating_scale_type == BookClubConfiguration.RatingScaleType.TEN_POINT:
        return TenPointRateBookForm
    return RateBookForm


MAX_STAR_VALUE_LENGTH = 8


def tidy_word(word: str) -> str:
    """Normalize a typed word: NFKC (so look-alike forms match), invisible format characters removed, trimmed."""
    normalized = unicodedata.normalize("NFKC", word)
    return "".join(char for char in normalized if unicodedata.category(char) != "Cf").strip()


class WordListField(forms.Field):
    """Rating words with their star values, one row per word, best first.

    Cleans to a list of (word, star value text) pairs: rows without a word are dropped and each word is trimmed.
    """

    def __init__(self, **kwargs: object) -> None:
        """Set up the field with the limits from CustomRatingScaleVersion."""
        kwargs.setdefault("widget", widgets.WordListWidget(limits=CustomRatingScaleVersion))
        super().__init__(**kwargs)  # type: ignore[arg-type]

    def to_python(self, value: object) -> list[tuple[str, str]]:
        """Turn the submitted rows into (word, star value) pairs, skipping rows with no word."""
        if value in (None, ""):
            return []
        pairs = []
        for item in value if isinstance(value, list | tuple) else [value]:  # type: ignore[union-attr]
            word, stars = item if isinstance(item, list | tuple) else (item, "")
            text = tidy_word(str(word))
            if text:
                pairs.append((text, str(stars or "").strip()))
        return pairs


class RatingScalePreferenceForm(forms.Form):
    """Pick the scale you rate books on, or write your own words with what each is worth.

    Words are entered best first, one per row, each with a value from half a star to 5 stars.
    They're stored worst first. Clubs convert every rating to their own scale with those values.
    If no values are sent at all, the words are evenly spaced (word k of n is k/n of the scale).
    """

    preference = forms.ChoiceField(
        choices=User.RatingScalePreference.choices,
        widget=forms.RadioSelect(),
        label="Rate books on",
    )
    words = WordListField(
        required=False,
        label="Your words",
        help_text="Put your best word at the top, and pick how many stars each word is worth",
    )

    def clean(self) -> dict[str, Any]:
        """Check the words and their values when the member picked their own words."""
        cleaned = super().clean() or {}
        if cleaned.get("preference") != User.RatingScalePreference.CUSTOM:
            return cleaned
        pairs = cleaned.get("words") or []
        words = [word for word, _ in pairs]
        low, high = CustomRatingScaleVersion.MIN_WORDS, CustomRatingScaleVersion.MAX_WORDS
        if not low <= len(words) <= high:
            self.add_error("words", f"Use {low} to {high} words.")
        elif any("\n" in word or "\r" in word for word in words):
            self.add_error("words", "Put one word in each row.")
        elif too_long := [w for w in words if len(w) > CustomRatingScaleVersion.MAX_WORD_LENGTH]:
            limit = CustomRatingScaleVersion.MAX_WORD_LENGTH
            self.add_error("words", f'Keep each word to {limit} characters ("{too_long[0][:limit]}…" is longer).')
        elif not all(CustomRatingScaleVersion.is_visible(w) for w in words):
            self.add_error("words", "Each word needs at least one letter, number or symbol you can see.")
        elif len({CustomRatingScaleVersion.comparable(w) for w in words}) != len(words):
            self.add_error("words", "Each word can only be used once.")
        else:
            self._clean_values([stars for _, stars in pairs])
        return cleaned

    def _clean_values(self, raw: list[str]) -> None:
        """Check the star values (best first): all empty for even spacing, or half stars from 0.5 to 5, falling."""
        if not any(raw):
            self.cleaned_data["word_values"] = None
            return
        top = CustomRatingScaleVersion.TOP_VALUE
        values: list[float] = []
        for text in raw:
            number = self._half_stars(text, top)
            if number is None:
                self.add_error("words", f"Give every word a star value from half a star to {top} stars.")
                return
            values.append(number)
        if any(upper <= lower for upper, lower in itertools.pairwise(values)):
            self.add_error("words", "Give each word more stars than the word below it.")
            return
        self.cleaned_data["word_values"] = values

    @staticmethod
    def _half_stars(text: str, top: int) -> float | None:
        """Read a star value: a half star from 0.5 to top, or None. Range is checked before any arithmetic."""
        if len(text) > MAX_STAR_VALUE_LENGTH:
            return None
        try:
            number = Decimal(text)
        except InvalidOperation:
            return None
        if not number.is_finite() or not 0 < number <= top:
            return None
        doubled = number * 2
        return float(number) if doubled == doubled.to_integral_value() else None

    def words_worst_first(self) -> list[str]:
        """Return the cleaned words in storage order, worst first (the form takes them best first)."""
        return [word for word, _ in reversed(self.cleaned_data.get("words") or [])]

    def values_worst_first(self) -> list[float] | None:
        """Return the star values in storage order, worst first, or None for evenly spaced words."""
        values = self.cleaned_data.get("word_values")
        return None if values is None else list(reversed(values))


class UserProfileForm(forms.Form):
    """Form for updating user profile information.

    Allows users to modify their username, first name, last name, Goodreads profile URL,
    and profile picture. Username must be unique across all users.
    """

    username = forms.CharField(
        max_length=150,
        required=True,
        help_text="Username must be unique",
        error_messages={
            "required": "Username is required.",
            "max_length": "Username cannot exceed 150 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "Username", "class": "pg-input pg-input-bordered w-full"}),
    )
    first_name = forms.CharField(
        max_length=150,
        required=False,
        error_messages={
            "max_length": "First name cannot exceed 150 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "First name", "class": "pg-input pg-input-bordered w-full"}),
    )
    last_name = forms.CharField(
        max_length=150,
        required=False,
        error_messages={
            "max_length": "Last name cannot exceed 150 characters.",
        },
        widget=forms.TextInput(attrs={"placeholder": "Last name", "class": "pg-input pg-input-bordered w-full"}),
    )
    goodreads_profile = forms.URLField(
        max_length=500,
        required=False,
        help_text="Your Goodreads profile URL",
        error_messages={
            "max_length": "URL cannot exceed 500 characters.",
            "invalid": "Please enter a valid URL.",
        },
        widget=forms.URLInput(
            attrs={
                "placeholder": "https://www.goodreads.com/user/show/123456",
                "class": "pg-input pg-input-bordered w-full",
            }
        ),
    )
    profile_picture = forms.ImageField(
        required=False,
        help_text="Max 10MB, PNG/JPEG only",
        error_messages={
            "invalid_image": "Please upload a valid image file.",
        },
        widget=forms.FileInput(
            attrs={
                "accept": "image/png,image/jpeg",
                "class": "pg-file-input pg-file-input-bordered w-full",
                # Datastar's @post({contentType: 'form'}) patches the DOM instead of
                # reloading the page, so this <input type="file"> survives a submit and
                # keeps its selected file. Without this, a later, unrelated submit of the
                # same form would silently re-send (and re-upload) a stale selection. See
                # issue #209.
                "data-on:datastar-fetch": (
                    "evt.detail.type === 'finished' && evt.detail.el === el.closest('form') && (el.value = '')"
                ),
            }
        ),
    )
    remove_profile_picture = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "pg-checkbox pg-checkbox-primary"}),
        label="Remove current profile picture",
    )

    def clean_profile_picture(self) -> UploadedFile | None:
        """Validate the profile picture upload.

        Returns:
            The cleaned profile picture file.

        Raises:
            ValidationError: If validation fails.
        """
        file = self.cleaned_data.get("profile_picture")
        if file:
            validate_image_file(file)
        return file


class VotingPollsConfigForm(forms.Form):
    """Form for configuring voting permissions and poll suggester settings for a book club.

    Validates that X and Y values are provided when read_x_of_y type is selected,
    and that X is not greater than Y. Also validates that X value is provided when
    pick_x poll suggester type is selected.
    """

    voting_permission_type = forms.ChoiceField(
        choices=BookClubConfiguration.VotingPermissionType.choices,
        required=True,
        label="Voting Permission Type",
        error_messages={"required": "Voting permission type is required."},
        widget=forms.RadioSelect(),
        help_text="Choose who is eligible to vote in book polls",
    )
    voting_permission_x = forms.IntegerField(
        required=False,
        min_value=1,
        label="Books Read (X)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={"placeholder": "e.g., 2", "min": "1", "class": "pg-input pg-input-bordered w-24"}
        ),
        help_text="Number of books that must be read",
    )
    voting_permission_y = forms.IntegerField(
        required=False,
        min_value=1,
        label="Out of Last Books (Y)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={
                "placeholder": "e.g., 3",
                "min": "1",
                "class": "pg-input pg-input-bordered w-24",
            }
        ),
        help_text="Total number of recent books to consider",
    )
    poll_suggestor_type = forms.ChoiceField(
        choices=BookClubConfiguration.PollSuggesterType.choices,
        required=True,
        label="Book Poll Suggester Type",
        error_messages={"required": "Book poll suggester type is required."},
        widget=forms.RadioSelect(),
        help_text="Choose who can add options to book polls",
    )
    poll_suggestor_x = forms.IntegerField(
        required=False,
        min_value=1,
        label="Number of Members (X)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={
                "placeholder": "e.g., 3",
                "min": "1",
                "class": "pg-input pg-input-bordered w-24",
            }
        ),
    )
    restrict_voting_bad_standing = forms.BooleanField(
        required=False,
        label="Restrict voting for bad standing members",
        widget=forms.CheckboxInput(attrs={}),
        help_text="Prevent members in bad standing from voting in book polls",
    )
    restrict_suggesting_bad_standing = forms.BooleanField(
        required=False,
        label="Restrict suggesting for bad standing members",
        widget=forms.CheckboxInput(attrs={}),
        help_text="Prevent members in bad standing from suggesting books for book polls",
    )
    allow_suggestion_notes = forms.BooleanField(
        required=False,
        label="Let suggesters add a note",
        widget=forms.CheckboxInput(attrs={}),
        help_text="Members can add a short note on why they picked a book. Voters see it on the poll.",
    )
    suggestor_permission_type = forms.ChoiceField(
        choices=BookClubConfiguration.SuggesterPermissionType.choices,
        required=True,
        label="Suggester Permission Type",
        error_messages={"required": "Suggester permission type is required."},
        widget=forms.RadioSelect(),
        help_text="Choose reading requirements for suggesting books in polls",
    )
    suggestor_permission_x = forms.IntegerField(
        required=False,
        min_value=1,
        label="Books Read (X)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={"placeholder": "e.g., 2", "min": "1", "class": "pg-input pg-input-bordered w-24"}
        ),
        help_text="Number of books that must be read",
    )
    suggestor_permission_y = forms.IntegerField(
        required=False,
        min_value=1,
        label="Out of Last Books (Y)",
        error_messages={
            "min_value": "Must be at least 1.",
            "invalid": "Please enter a valid number.",
        },
        widget=forms.NumberInput(
            attrs={
                "placeholder": "e.g., 3",
                "min": "1",
                "class": "pg-input pg-input-bordered w-24",
            }
        ),
        help_text="Total number of recent books to consider",
    )

    def clean(self) -> dict[str, Any]:
        """Validate the voting permission and poll suggester configuration.

        Returns:
            The cleaned form data.

        Raises:
            ValidationError: If read_x_of_y type is selected but X or Y values are missing,
                           or if X is greater than Y, or if pick_x type is selected but X value is missing.
        """
        cleaned_data = super().clean()
        if cleaned_data is None:
            cleaned_data = {}

        voting_type = cleaned_data.get("voting_permission_type")
        x_value = cleaned_data.get("voting_permission_x")
        y_value = cleaned_data.get("voting_permission_y")

        if voting_type in [
            BookClubConfiguration.VotingPermissionType.READ_X_OF_Y,
            BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y,
        ]:
            if x_value is None or y_value is None:
                msg = "Both X and Y values are required for this voting permission type."
                raise ValidationError(msg)

            if x_value > y_value:
                msg = "Books read (X) cannot be greater than total books (Y)."
                raise ValidationError(msg)

        poll_suggestor_type = cleaned_data.get("poll_suggestor_type")
        poll_suggestor_x_value = cleaned_data.get("poll_suggestor_x")

        if poll_suggestor_type == BookClubConfiguration.PollSuggesterType.PICK_X and poll_suggestor_x_value is None:
            msg = "Number of members (X) is required for 'Pick X Members' book poll suggester type."
            raise ValidationError(msg)

        # Validate suggester reading permissions
        suggester_perm_type = cleaned_data.get("suggestor_permission_type")
        suggester_x = cleaned_data.get("suggestor_permission_x")
        suggester_y = cleaned_data.get("suggestor_permission_y")

        if suggester_perm_type in [
            BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y,
            BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y,
        ]:
            if suggester_x is None or suggester_y is None:
                msg = "Both X and Y values are required for this suggester permission type."
                raise ValidationError(msg)
            if suggester_x > suggester_y:
                msg = "Books read (X) cannot be greater than total books (Y)."
                raise ValidationError(msg)

        return cleaned_data


class PreferencesConfigForm(forms.Form):
    """Form for configuring book club preferences (rotation, rating scale, and visibility)."""

    rotation_enabled = forms.BooleanField(
        required=False,
        label="Enable Member Rotation",
        widget=forms.CheckboxInput(attrs={}),
        help_text="Track member rotation with an in-rotation/out-of-rotation system",
    )
    rating_scale_type = forms.ChoiceField(
        choices=BookClubConfiguration.RatingScaleType.choices,
        required=True,
        label="Rating Scale",
        error_messages={"required": "Rating scale type is required."},
        widget=forms.RadioSelect(),
        help_text="Choose the rating scale members will use for book ratings",
    )
    show_ratings_before_closed = forms.BooleanField(
        required=False,
        label="Show Ratings Before Book Closes",
        widget=forms.CheckboxInput(attrs={}),
        help_text="When enabled, members can see others' ratings immediately after submitting their own rating",
    )


class PollSuggesterSelectionForm(forms.Form):
    """Form for CSRF protection when selecting poll suggesters for PICK_X polls.

    Selection mode and member selection are now managed in session state via DataStar.
    This form only provides CSRF protection for the final submission.
    """

    def __init__(self, *args: object, max_members: int | None = None, **kwargs: object) -> None:
        """Initialize the form.

        Args:
            max_members: Maximum number of members (kept for backward compatibility, not used).
            *args: Variable length argument list.
            **kwargs: Arbitrary keyword arguments.
        """
        _ = max_members  # Kept for backward compatibility with existing view code
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]


class DeleteBookClubConfirmForm(forms.Form):
    """Form for confirming book club deletion with typed name verification.

    Requires the user to type the exact book club name to confirm deletion.
    """

    confirmation_name = forms.CharField(
        max_length=255,
        required=True,
        label="Type the book club name to confirm",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Type book club name here",
                "autocomplete": "off",
            }
        ),
    )

    def __init__(self, *args: object, book_club_name: str | None = None, **kwargs: object) -> None:
        """Initialize the form with the book club name to validate against.

        Args:
            book_club_name: The exact name of the book club to validate against.
            *args: Variable length argument list.
            **kwargs: Arbitrary keyword arguments.
        """
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.book_club_name = book_club_name

    def clean_confirmation_name(self) -> str:
        """Validate that the typed name matches the book club name exactly.

        Returns:
            The cleaned confirmation name.

        Raises:
            ValidationError: If the typed name doesn't match the book club name.
        """
        confirmation_name = self.cleaned_data.get("confirmation_name", "").strip()
        if confirmation_name != self.book_club_name:
            msg = (
                f"The name you entered does not match. Please type '{self.book_club_name}' exactly to confirm deletion."
            )
            raise ValidationError(msg)
        return confirmation_name


class UserFeedbackForm(forms.Form):
    """Form for submitting user feedback with optional screenshot."""

    feedback_type = forms.ChoiceField(
        choices=[
            ("", "Select a feedback type..."),
            ("idea", "Idea - Suggest a new feature"),
            ("bug", "Bug - Report something broken"),
            ("challenge", "Challenging Experience - Share usability issues"),
        ],
        required=True,
        label="What type of feedback are you sharing?",
        widget=forms.Select(),
    )

    description = forms.CharField(
        max_length=5000,
        required=True,
        label="Tell us more",
        widget=forms.Textarea(
            attrs={
                "rows": 6,
                "placeholder": "Describe your feedback in detail. What were you trying to do? What happened?",
            }
        ),
    )

    screenshot = forms.ImageField(
        required=False,
        label="Screenshot (optional)",
        help_text="Max 10MB, PNG/JPEG only.",
        error_messages={"invalid_image": "Please upload a valid image file."},
        widget=forms.FileInput(
            attrs={
                "accept": "image/png,image/jpeg",
                # The view returns a fresh empty form so another piece of feedback can be
                # submitted, but Datastar patches that in rather than reloading, and a
                # <input type="file"> keeps its selection across a patch. Without this,
                # the next submission silently re-attaches the previous screenshot. Same
                # defect as issue #209; see docs/datastar-stale-form-state.md.
                "data-on:datastar-fetch": (
                    "evt.detail.type === 'finished' && evt.detail.el === el.closest('form') && (el.value = '')"
                ),
            }
        ),
    )

    def clean_screenshot(self) -> UploadedFile | None:
        """Validate screenshot if provided.

        Returns:
            The validated screenshot file or None.

        Raises:
            ValidationError: If the screenshot is invalid.
        """
        screenshot = self.cleaned_data.get("screenshot")
        if screenshot:
            validate_image_file(screenshot)
        return screenshot


class NotificationPreferencesForm(forms.ModelForm):
    """Per-type push notification preferences for the current user."""

    class Meta:
        """Meta options."""

        model = User
        fields: ClassVar = ["notify_sticker_awarded", "notify_meeting_rsvp"]
        labels: ClassVar = {"notify_sticker_awarded": "Stickers", "notify_meeting_rsvp": "Meeting RSVPs"}
        help_texts: ClassVar = {
            "notify_sticker_awarded": "Tell me when I earn a sticker in one of my clubs.",
            "notify_meeting_rsvp": "Tell me when someone says they're going, might go or can't go to a meeting I lead.",
        }
        widgets: ClassVar = {
            "notify_sticker_awarded": forms.CheckboxInput(attrs={"class": "pg-toggle"}),
            "notify_meeting_rsvp": forms.CheckboxInput(attrs={"class": "pg-toggle"}),
        }
