"""Book club views and management."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from guardian.decorators import permission_required

from core.forms import AddMemberForm, BookClubCreateForm, MarkBookReadForm, RateBookForm, VotingPermissionConfigForm
from core.models import BookClub, BookClubConfiguration, BookClubMembership, BookClubPoll, BookClubRating, Meeting

logger = logging.getLogger("django")

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


@require_GET
@login_required
def book_club_list_view(request: HttpRequest) -> TemplateResponse:
    """Render the book club list page.

    Shows all book clubs the authenticated user is a member of,
    with manage buttons for clubs where the user is an admin.
    """
    username = str(request.user)
    memberships = BookClubMembership.objects.for_user(username).with_book_club()

    book_clubs_data = [
        {
            "book_club": membership.book_club,
            "is_admin": membership.is_admin,
        }
        for membership in memberships
    ]

    return TemplateResponse(
        request,
        "core/book_club_list.html",
        {"book_clubs": book_clubs_data},
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_detail_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the book club detail page.

    Shows configuration, members, active poll, current book, and admin information for a specific book club.
    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    book_club_with_config = BookClub.objects.with_configuration().with_current_book().get(id=book_club_id)
    members_data = book_club.get_members_data()
    config = book_club_with_config.get_configuration()
    active_poll = BookClubPoll.objects.get_active_poll_for_book_club(book_club)
    current_book = book_club_with_config.current_book

    # Get most recent closed poll (last 24 hours)
    most_recent_closed_poll = (
        BookClubPoll.objects.filter(book_club=book_club)
        .recently_closed(hours=24)
        .with_options()
        .order_by("-poll_closes_at")
        .first()
    )

    # Get upcoming meetings
    upcoming_meetings = (
        Meeting.objects.filter(book_club=book_club)
        .upcoming()
        .select_related(
            "book",
            "in_charge_user",
        )
    )

    # Get meeting and reading status for current book (sync operations)
    current_book_meeting = None
    user_reading_status = None
    if current_book:
        # Get the meeting for the current book (using sync query)
        upcoming_meeting = (
            Meeting.objects.filter(
                book_club=book_club,
                book=current_book,
                meeting_at__gte=timezone.now(),
            )
            .order_by("meeting_at")
            .first()
        )

        if upcoming_meeting:
            current_book_meeting = upcoming_meeting
        else:
            # Fall back to the most recent past meeting
            current_book_meeting = (
                Meeting.objects.filter(
                    book_club=book_club,
                    book=current_book,
                )
                .order_by("-meeting_at")
                .first()
            )

        # Get user's reading status for this meeting
        if current_book_meeting:
            try:
                user_reading_status = BookClubRating.objects.get(
                    meeting=current_book_meeting,
                    rated_by_user=request.user,
                )
            except BookClubRating.DoesNotExist:
                user_reading_status = None

    # Initialize forms for rating
    rate_form = RateBookForm(
        initial={"rating": user_reading_status.rating if user_reading_status and user_reading_status.rating else None}
    )

    # Get reading history with ratings
    reading_history = book_club.get_reading_history()

    return TemplateResponse(
        request,
        "core/book_club_detail.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "members": members_data,
            "configuration": config,
            "active_poll": active_poll,
            "current_book": current_book,
            "most_recent_closed_poll": most_recent_closed_poll,
            "upcoming_meetings": upcoming_meetings,
            "current_book_meeting": current_book_meeting,
            "user_reading_status": user_reading_status,
            "rate_form": rate_form,
            "reading_history": reading_history,
        },
    )


@require_http_methods(["GET", "POST"])
@login_required
def book_club_create_view(request: HttpRequest) -> HttpResponse:
    """Render and handle the book club creation form.

    GET: Display the form
    POST: Create the book club, configuration, and make the user an admin member
    """
    if request.method == "POST":
        form = BookClubCreateForm(request.POST)

        if form.is_valid():
            book_club = BookClub.objects.create_with_admin(
                name=form.cleaned_data["name"],
                admin_user=request.user,
            )

            messages.success(request, f"Book club '{book_club.name}' created successfully!")
            return redirect("book_club_detail", book_club_id=book_club.id)

        return TemplateResponse(
            request,
            "core/book_club_create.html",
            {"form": form},
        )

    return TemplateResponse(
        request,
        "core/book_club_create.html",
        {"form": BookClubCreateForm()},
    )


@require_GET
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def book_club_manage_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the book club management page.

    Displays forms to add members and manage admin privileges.
    Form submissions are handled by separate datastar endpoints.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    all_memberships = BookClubMembership.objects.for_book_club(book_club)

    return TemplateResponse(
        request,
        "core/book_club_manage.html",
        {
            "book_club": book_club,
            "memberships": all_memberships,
            "add_member_form": AddMemberForm(),
        },
    )


@require_POST
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def add_member_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Handle adding a member to the book club via datastar.

    Validates the form, adds the member, and returns an updated members list fragment.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    form = AddMemberForm(request.POST, book_club=book_club)

    if form.is_valid():
        user = form.cleaned_data["username"]
        book_club.add_member(user, is_admin=False)
        messages.success(request, f"{user.username} added to the book club!")

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships, "add_member_form": form}

    return TemplateResponse(request, "core/book_club_manage.html", context)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def grant_admin_view(request: HttpRequest, book_club_id: str, membership_id: str) -> TemplateResponse:
    """Handle granting admin privileges via datastar.

    Uses the membership_id from the URL to grant admin privileges.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
        if member.grant_admin():
            messages.success(request, f"{member.user.username} is now an admin!")
        else:
            messages.info(request, f"{member.user.username} is already an admin.")
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships, "add_member_form": AddMemberForm()}

    return TemplateResponse(request, "core/book_club_manage.html", context)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def remove_admin_view(request: HttpRequest, book_club_id: str, membership_id: str) -> TemplateResponse:
    """Handle removing admin privileges via datastar.

    Uses the membership_id from the URL to remove admin privileges.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )
    requesting_user = membership.user

    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
        try:
            if member.remove_admin(requesting_user):
                messages.success(request, f"{member.user.username} is no longer an admin.")
            else:
                messages.info(request, f"{member.user.username} is not an admin.")
        except PermissionError as e:
            messages.error(request, str(e))
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships, "add_member_form": AddMemberForm()}

    return TemplateResponse(request, "core/book_club_manage.html", context)


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def mark_current_book_read_view(request: HttpRequest, book_club_id: str) -> HttpResponse | TemplateResponse:
    """Mark the current book as read for the authenticated user.

    Creates a BookClubRating entry with rating=None to indicate the book
    has been marked as read but not yet rated.

    Returns a partial update via Datastar or redirects on error.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    form = MarkBookReadForm(request.POST)

    if not form.is_valid():
        messages.error(request, "Invalid request.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Check if there's a current book
    if not book_club.current_book:
        messages.error(request, "No current book is set for this book club.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Get the meeting for the current book
    upcoming_meeting = (
        Meeting.objects.filter(
            book_club=book_club,
            book=book_club.current_book,
            meeting_at__gte=timezone.now(),
        )
        .order_by("meeting_at")
        .first()
    )

    current_book_meeting = (
        upcoming_meeting
        or Meeting.objects.filter(
            book_club=book_club,
            book=book_club.current_book,
        )
        .order_by("-meeting_at")
        .first()
    )

    if not current_book_meeting:
        messages.error(request, "No meeting exists for the current book. Please schedule a meeting first.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Check if user has already marked as read
    existing_rating = BookClubRating.objects.filter(
        meeting=current_book_meeting,
        rated_by_user=request.user,
    ).first()

    if existing_rating:
        messages.info(request, "You've already marked this book as read.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Create the rating entry with rating=None
    BookClubRating.objects.create(
        meeting=current_book_meeting,
        rated_by_user=request.user,
        rating=None,
    )

    messages.success(request, f"Marked '{book_club.current_book.title}' as read!")

    # Get updated status for partial
    user_reading_status = BookClubRating.objects.get(
        meeting=current_book_meeting,
        rated_by_user=request.user,
    )
    rate_form = RateBookForm()

    # Return the partial update
    return TemplateResponse(
        request,
        "core/book_club_detail.html",
        {
            "book_club": book_club,
            "current_book": book_club.current_book,
            "current_book_meeting": current_book_meeting,
            "user_reading_status": user_reading_status,
            "rate_form": rate_form,
            "is_admin": book_club.memberships.filter(user=request.user, is_admin=True).exists(),
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def reading_history_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the full reading history page for a book club.

    Shows all books that have been read with member ratings and meeting details.
    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Get reading history with ratings
    reading_history = book_club.get_reading_history()

    # Add flag for whether current user has rated each book
    for entry in reading_history:
        entry["user_has_rated"] = any(rating["user"].id == request.user.id for rating in entry["ratings"])

    return TemplateResponse(
        request,
        "core/reading_history.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "reading_history": reading_history,
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def rate_current_book_view(request: HttpRequest, book_club_id: str) -> HttpResponse | TemplateResponse:
    """Rate the current book for the authenticated user.

    Expects a 'rating' POST parameter with a value between 1.0 and 10.0.
    Creates or updates a BookClubRating entry. Rating a book implicitly
    marks it as read.

    Returns a partial update via Datastar or redirects on error.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Check if there's a current book
    if not book_club.current_book:
        messages.error(request, "No current book is set for this book club.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Get the meeting for the current book
    upcoming_meeting = (
        Meeting.objects.filter(
            book_club=book_club,
            book=book_club.current_book,
            meeting_at__gte=timezone.now(),
        )
        .order_by("meeting_at")
        .first()
    )

    if upcoming_meeting:
        meeting = upcoming_meeting
    else:
        # Fall back to the most recent past meeting
        meeting = (
            Meeting.objects.filter(
                book_club=book_club,
                book=book_club.current_book,
            )
            .order_by("-meeting_at")
            .first()
        )

    if not meeting:
        messages.error(request, "No meeting exists for the current book. Please schedule a meeting first.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Validate and get the rating using the form
    form = RateBookForm(request.POST)

    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))
        return redirect("book_club_detail", book_club_id=book_club_id)

    rating_value = form.cleaned_data["rating"]

    # Create or update the rating
    existing_rating = BookClubRating.objects.filter(
        meeting=meeting,
        rated_by_user=request.user,
    ).first()

    if existing_rating:
        existing_rating.rating = rating_value
        existing_rating.save()
        messages.success(request, f"Updated your rating for '{book_club.current_book.title}' to {rating_value}/10!")
    else:
        BookClubRating.objects.create(
            meeting=meeting,
            rated_by_user=request.user,
            rating=rating_value,
        )
        messages.success(request, f"Rated '{book_club.current_book.title}' {rating_value}/10!")

    # Get updated status for partial
    user_reading_status = BookClubRating.objects.get(
        meeting=meeting,
        rated_by_user=request.user,
    )
    rate_form = RateBookForm(initial={"rating": user_reading_status.rating})

    # Return the partial update
    return TemplateResponse(
        request,
        "core/book_club_detail.html",
        {
            "book_club": book_club,
            "current_book": book_club.current_book,
            "current_book_meeting": meeting,
            "user_reading_status": user_reading_status,
            "rate_form": rate_form,
            "is_admin": book_club.memberships.filter(user=request.user, is_admin=True).exists(),
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def rate_book_view(request: HttpRequest, book_club_id: str, meeting_id: str) -> HttpResponse:
    """Rate any book from a past meeting.

    This allows users to rate books they've read from any meeting (not just the current book).
    Expects a 'rating' POST parameter with a value between 1.0 and 10.0.
    Creates or updates a BookClubRating entry.

    Returns redirect to the referring page or book club detail page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    meeting = get_object_or_404(Meeting, id=meeting_id, book_club=book_club)

    # Validate and get the rating using the form
    form = RateBookForm(request.POST)

    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))
        return redirect(request.META.get("HTTP_REFERER", "book_club_detail"), book_club_id=book_club_id)

    rating_value = form.cleaned_data["rating"]

    # Create or update the rating
    existing_rating = BookClubRating.objects.filter(
        meeting=meeting,
        rated_by_user=request.user,
    ).first()

    if existing_rating:
        existing_rating.rating = rating_value
        existing_rating.save()
        messages.success(request, f"Updated your rating for '{meeting.book.title}' to {rating_value}/10!")
    else:
        BookClubRating.objects.create(
            meeting=meeting,
            rated_by_user=request.user,
            rating=rating_value,
        )
        messages.success(request, f"Rated '{meeting.book.title}' {rating_value}/10!")

    # Redirect back to the referring page
    referer = request.META.get("HTTP_REFERER")
    if referer:
        return redirect(referer)
    return redirect("book_club_detail", book_club_id=book_club_id)


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def book_club_config_view(request: HttpRequest, book_club_id: str) -> TemplateResponse | HttpResponse:
    """View for configuring book club voting permissions.

    GET: Display the configuration form with current settings.
    POST: Update the configuration with new settings.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    config = book_club.get_configuration()

    if not config:
        # Create default configuration if it doesn't exist
        config = BookClubConfiguration.objects.create(book_club=book_club)

    if request.method == "POST":
        form = VotingPermissionConfigForm(request.POST)
        if form.is_valid():
            # Update the configuration
            config.voting_permission_type = form.cleaned_data["voting_permission_type"]
            config.voting_permission_x = form.cleaned_data.get("voting_permission_x")
            config.voting_permission_y = form.cleaned_data.get("voting_permission_y")

            # Clear X and Y if not using read_x_of_y type
            if config.voting_permission_type != BookClubConfiguration.VotingPermissionType.READ_X_OF_Y:
                config.voting_permission_x = None
                config.voting_permission_y = None

            config.save()
            messages.success(request, "Voting permission settings updated successfully!")
            return redirect("book_club_detail", book_club_id=book_club_id)
    else:
        # Pre-populate form with current configuration
        initial_data = {
            "voting_permission_type": config.voting_permission_type,
            "voting_permission_x": config.voting_permission_x,
            "voting_permission_y": config.voting_permission_y,
        }
        form = VotingPermissionConfigForm(initial=initial_data)

    return TemplateResponse(
        request,
        "core/book_club_config.html",
        {
            "book_club": book_club,
            "form": form,
            "config": config,
        },
    )
