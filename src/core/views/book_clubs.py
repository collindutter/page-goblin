"""Book club views and management."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from actstream import action
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from guardian.decorators import permission_required

from core.forms import (
    AddMemberForm,
    BookClubCreateForm,
    BookClubMetadataForm,
    BookForm,
    CurrentBookStatusForm,
    JoinBookClubForm,
    RateBookForm,
    UpdateMemberStatusForm,
    VotingPermissionConfigForm,
)
from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubCycle,
    BookClubMembership,
    BookClubPollOption,
    BookClubRating,
    Meeting,
    MeetingProposal,
    User,
)

logger = logging.getLogger("django")

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


@require_GET
@login_required
def book_club_list_view(request: HttpRequest) -> HttpResponse:
    """Render the book club list page.

    Shows all book clubs the authenticated user is a member of,
    with manage buttons for clubs where the user is an admin.
    Redirects to dashboard if user has no book clubs.
    """
    username = str(request.user)
    memberships = BookClubMembership.objects.for_user(username).select_related("book_club__current_book")

    book_clubs_data = [
        {
            "book_club": membership.book_club,
            "is_admin": membership.is_admin,
        }
        for membership in memberships
    ]

    # Redirect to dashboard if user has no book clubs
    if not book_clubs_data:
        return redirect("index")

    return TemplateResponse(
        request,
        "core/book_club_list.html",
        {"book_clubs": book_clubs_data},
    )


def _build_full_page_context(
    request: HttpRequest,
    book_club: BookClub,
    membership: BookClubMembership,
) -> dict:
    """Build full context for book club detail page including all tabs."""
    context = book_club.get_detail_context(request, membership)
    context["members_count"] = len(context["members"])

    # Members tab context
    members = list(BookClubMembership.objects.for_book_club(book_club))
    active_cycle = book_club.get_active_cycle()
    context["in_cycle_count"] = _add_cycle_status_to_members(members, active_cycle)
    context["members"] = members
    context["add_member_form"] = AddMemberForm() if membership.is_admin else None
    context["status_choices"] = BookClubMembership.Status

    # Books tab context
    context["all_books"] = book_club.get_all_books()

    # Meetings tab context
    next_meeting = (
        Meeting.objects.filter(book_club=book_club, meeting_at__gte=timezone.now())
        .select_related("book", "in_charge_user", "proposal")
        .order_by("meeting_at")
        .first()
    )
    context["next_meeting"] = next_meeting
    proposals = book_club.meeting_proposals.select_related("created_by").filter(
        status__in=[MeetingProposal.Status.OPEN, MeetingProposal.Status.DRAFT]
    )
    context["proposals"] = proposals

    # Admin tab context (if admin)
    if membership.is_admin:
        context["available_books"] = book_club.get_all_books()

    return context


def _handle_current_book_update(
    request: HttpRequest,
    book_club: BookClub,
    membership: BookClubMembership,
) -> TemplateResponse:
    """Handle PATCH request to update or clear current book."""
    username = str(request.user)

    # Require admin permission
    if not book_club.is_admin(request.user):  # type: ignore[arg-type]
        messages.error(request, "You don't have permission to change the current book.")
        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Parse PATCH data
    try:
        data = QueryDict(request.body)
        book_id = data.get("current_book", "").strip()
    except UnicodeDecodeError:
        messages.error(request, "Invalid request data.")
        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Clear current book if empty/null
    if not book_id or book_id.lower() == "null":
        if not book_club.current_book:
            messages.info(request, "No current book is set.")
        else:
            try:
                _, previous_book = book_club.clear_current_book(cleared_by_user=request.user)  # type: ignore[arg-type]
                if previous_book:
                    messages.success(request, f"Cleared current book (was '{previous_book.title}')")
            except PermissionError:
                messages.error(request, "You must be an admin to clear the current book.")

        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Set specified book as current
    logger.info("Setting current book to ID %s for book club %s by user %s", book_id, book_club.id, username)
    book = get_object_or_404(Book, id=book_id)

    try:
        book_club.set_current_book(book=book, set_by_user=request.user, poll=None)  # type: ignore[arg-type]
        messages.success(request, f"Current book set to '{book.title}'")
    except PermissionError:
        messages.error(request, "You don't have permission to change the current book.")

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["GET", "POST", "PATCH"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_detail_view(
    request: HttpRequest, book_club_id: str
) -> HttpResponse | HttpResponseForbidden | TemplateResponse:
    """Render the unified book club detail page with all tabs or handle tab actions.

    GET: Shows all tabs (overview, members, books, meetings, admin) in a single page.
         Client-side Datastar handles tab visibility based on URL hash.
    POST: Add new member (admin only) - returns updated members tab content.
    PATCH: Updates the current_book field (requires admin permission).

    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Handle PATCH request
    if request.method == "PATCH":
        return _handle_current_book_update(request, book_club, membership)

    # Handle POST request - add member
    if request.method == "POST":
        # Admin-only check
        if not membership.is_admin:
            return HttpResponseForbidden("Admin permission required")

        form = AddMemberForm(request.POST, book_club=book_club)
        if form.is_valid():
            user = form.cleaned_data["username"]
            book_club.add_member(user, is_admin=False, added_by_user=request.user)  # type: ignore[arg-type]
            messages.success(request, f"{user.username} added to the book club!")

        # Return partial update for datastar
        context = book_club.get_detail_context(request, membership)

        # Add cycle status to members
        members = list(BookClubMembership.objects.for_book_club(book_club))
        active_cycle = book_club.get_active_cycle()
        context["in_cycle_count"] = _add_cycle_status_to_members(members, active_cycle)
        context["members"] = members
        context["add_member_form"] = form
        context["status_choices"] = BookClubMembership.Status
        return TemplateResponse(request, "core/book_club_tabs/_members_content.html", context)

    # Handle GET request - gather context for ALL tabs
    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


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


@require_POST
@login_required
def join_book_club_view(request: HttpRequest) -> HttpResponse:
    """Handle joining a book club via shortcode.

    POST: Validate shortcode and add user as member
    """
    form = JoinBookClubForm(request.POST)

    if form.is_valid():
        shortcode = form.cleaned_data["shortcode"]
        book_club = get_object_or_404(BookClub, shortcode=shortcode)

        # Check if user is already a member
        if book_club.is_member(request.user):  # type: ignore[arg-type]
            messages.info(request, f"You're already a member of '{book_club.name}'!")
            return redirect("book_club_detail", book_club_id=book_club.id)

        # Add user as a regular member (not admin)
        try:
            book_club.add_member(
                user=request.user,  # type: ignore[arg-type]
                is_admin=False,
                added_by_user=request.user,  # type: ignore[arg-type]
            )
            messages.success(request, f"You've joined '{book_club.name}'!")
            return redirect("book_club_detail", book_club_id=book_club.id)
        except ValueError as e:
            # This shouldn't happen since we check is_member above, but handle it anyway
            messages.error(request, str(e))
            return redirect("index")

    # Form is invalid - show error and redirect back
    for error_list in form.errors.values():
        for error in error_list:
            messages.error(request, str(error))

    return redirect("index")


@require_GET
def join_book_club_link_view(request: HttpRequest, shortcode: str) -> HttpResponse:
    """Handle one-click joining via shareable link.

    GET: Join book club via shortcode URL parameter

    If user is not authenticated, show them a landing page with book club info
    and a sign-in button. If authenticated, automatically join them.
    """
    # Normalize shortcode (uppercase, strip whitespace)
    shortcode = shortcode.strip().upper()

    # Lookup book club by shortcode
    book_club = get_object_or_404(BookClub, shortcode=shortcode)

    # If user is not authenticated, show them a landing page
    if not request.user.is_authenticated:
        return render(
            request,
            "core/join_book_club_link.html",
            {
                "book_club": book_club,
                "join_url": request.build_absolute_uri(),
            },
        )

    # Check if user is already a member
    if book_club.is_member(request.user):  # type: ignore[arg-type]
        messages.info(request, f"You're already a member of '{book_club.name}'!")
        return redirect("book_club_detail", book_club_id=book_club.id)

    # Add user as a regular member (not admin)
    try:
        book_club.add_member(
            user=request.user,  # type: ignore[arg-type]
            is_admin=False,
            added_by_user=request.user,  # type: ignore[arg-type]
        )
        messages.success(request, f"You've joined '{book_club.name}'!")
        return redirect("book_club_detail", book_club_id=book_club.id)
    except ValueError as e:
        # This shouldn't happen since we check is_member above, but handle it anyway
        messages.error(request, str(e))
        return redirect("index")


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

        # Check if member is in good standing
        if member.status != BookClubMembership.Status.GOOD:
            messages.error(
                request,
                f"Cannot grant admin privileges to {member.user.username}. Member must be in good standing.",
            )
        elif member.grant_admin(granted_by_user=request.user):  # type: ignore[arg-type]
            messages.success(request, f"{member.user.username} is now an admin!")
        else:
            messages.info(request, f"{member.user.username} is already an admin.")
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # Render members tab with full context
    username = str(request.user)
    membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)
    context = book_club.get_detail_context(request, membership)
    context["active_tab"] = "members"
    context["members"] = BookClubMembership.objects.for_book_club(book_club)
    context["add_member_form"] = AddMemberForm()
    context["status_choices"] = BookClubMembership.Status

    return TemplateResponse(request, "core/book_club_tabs/_members_content.html", context)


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

    # Render members tab with full context
    context = book_club.get_detail_context(request, membership)
    context["active_tab"] = "members"
    context["members"] = BookClubMembership.objects.for_book_club(book_club)
    context["add_member_form"] = AddMemberForm()
    context["status_choices"] = BookClubMembership.Status

    return TemplateResponse(request, "core/book_club_tabs/_members_content.html", context)


@require_POST
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def update_member_status_view(request: HttpRequest, book_club_id: str, membership_id: str) -> TemplateResponse:
    """Handle updating member status via datastar.

    Uses the membership_id from the URL and status from request body.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    form = UpdateMemberStatusForm(request.POST)

    if form.is_valid():
        status = form.cleaned_data["status"]

        try:
            member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
            if member.set_status(new_status=status, changed_by_user=request.user):  # type: ignore[arg-type]
                status_display = member.get_status_display()
                messages.success(request, f"{member.user.username}'s status updated to {status_display}.")
            else:
                messages.info(request, f"{member.user.username} already has that status.")
        except BookClubMembership.DoesNotExist:
            messages.error(request, "Member not found.")
        except ValueError as e:
            messages.error(request, str(e))
    else:
        # Form validation failed
        errors = form.errors.get("status")
        if errors:
            messages.error(request, str(errors[0]))
        else:
            messages.error(request, "Invalid status value.")

    # Render members tab with full context
    username = str(request.user)
    membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)
    context = book_club.get_detail_context(request, membership)
    context["active_tab"] = "members"
    context["members"] = BookClubMembership.objects.for_book_club(book_club)
    context["add_member_form"] = AddMemberForm()
    context["status_choices"] = BookClubMembership.Status

    return TemplateResponse(request, "core/book_club_tabs/_members_content.html", context)


def _handle_rating_update(
    request: HttpRequest,
    book_club: BookClub,
    user: User,
    rating_value: float,
    current_book_meeting: Meeting | None,
) -> None:
    """Handle creating or updating a book rating.

    Args:
        request: The HTTP request
        book_club: The book club
        user: The user rating the book
        rating_value: The rating value (0.5-5.0)
        current_book_meeting: Optional associated meeting
    """
    _rating, created = BookClubRating.objects.create_or_update_rating(
        book=book_club.current_book,  # type: ignore[arg-type]
        book_club=book_club,
        user=user,
        rating_value=rating_value,
        meeting=current_book_meeting,
    )
    if created:
        messages.success(request, f"Rated '{book_club.current_book.title}' {rating_value}/5!")  # type: ignore[arg-type]
    else:
        messages.success(request, f"Updated your rating for '{book_club.current_book.title}' to {rating_value}/5!")  # type: ignore[arg-type]


def _handle_mark_as_read(
    request: HttpRequest,
    book_club: BookClub,
    user: User,
    existing_rating: BookClubRating | None,
    current_book_meeting: Meeting | None,
) -> None:
    """Mark a book as read.

    Args:
        request: The HTTP request
        book_club: The book club
        user: The user marking the book as read
        existing_rating: Any existing rating for this book
        current_book_meeting: Optional associated meeting
    """
    if existing_rating:
        messages.info(request, "You've already marked this book as read.")
    else:
        try:
            BookClubRating.objects.mark_as_read(
                book=book_club.current_book,  # type: ignore[arg-type]
                book_club=book_club,
                user=user,
                meeting=current_book_meeting,
            )
            messages.success(request, f"Marked '{book_club.current_book.title}' as read!")  # type: ignore[arg-type]
        except ValueError:
            messages.error(request, "Failed to mark book as read.")


def _handle_unmark_as_read(
    request: HttpRequest,
    book_club: BookClub,
    existing_rating: BookClubRating | None,
) -> None:
    """Unmark a book as read.

    Args:
        request: The HTTP request
        book_club: The book club
        existing_rating: Any existing rating for this book
    """
    if not existing_rating:
        messages.info(request, "Book is not marked as read.")
    elif existing_rating.rating is not None:
        messages.info(request, "You've rated this book. Remove the rating first to unmark as read.")
    else:
        existing_rating.delete()
        messages.success(request, f"Unmarked '{book_club.current_book.title}' as read.")  # type: ignore[arg-type]


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def update_current_book_status_view(request: HttpRequest, book_club_id: str) -> HttpResponse:
    """Update the reading status and/or rating for the current book.

    Accepts PATCH requests with optional 'read' (boolean) and 'rating' (decimal) fields.
    - If rating is provided: creates/updates rating (implicitly marks as read)
    - If read=true: marks as read without rating
    - If read=false: unmarks as read (only if no rating exists)

    Returns redirect with success/error messages.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Check if there's a current book
    if not book_club.current_book:
        messages.error(request, "No current book is set for this book club.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Validate form data
    form = CurrentBookStatusForm(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))
        return redirect("book_club_detail", book_club_id=book_club_id)

    read_status = form.cleaned_data.get("read")
    rating_value = form.cleaned_data.get("rating")

    # Try to find a meeting for the current book (for association, but not required)
    current_book_meeting = (
        Meeting.objects.filter(
            book_club=book_club,
            book=book_club.current_book,
        )
        .order_by("-meeting_at")
        .first()
    )

    # Check if user has existing rating
    existing_rating = BookClubRating.objects.filter(
        book=book_club.current_book,
        book_club=book_club,
        rated_by_user=request.user,
    ).first()

    # Handle rating update/creation
    if rating_value is not None:
        _handle_rating_update(request, book_club, request.user, rating_value, current_book_meeting)  # type: ignore[arg-type]
        return redirect("book_club_detail", book_club_id=book_club_id)

    # Handle read status toggle (only if no rating was provided)
    if read_status is not None:
        if read_status:
            _handle_mark_as_read(request, book_club, request.user, existing_rating, current_book_meeting)  # type: ignore[arg-type]
        elif read_status is False:
            _handle_unmark_as_read(request, book_club, existing_rating)

    return redirect("book_club_detail", book_club_id=book_club_id)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_books_list_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the full books list page for a book club.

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
        "core/book_club_books_list.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "reading_history": reading_history,
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_detail_view(request: HttpRequest, book_club_id: str, book_id: str) -> TemplateResponse:
    """Render the book detail page showing all information about a specific book.

    Shows:
    - Book metadata (title, author, external URL)
    - Meeting history (all meetings where this book was discussed)
    - Rating statistics (average, distribution, all member ratings)
    - Poll history (all polls where this book appeared)
    - Rating form if user hasn't rated

    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    book = get_object_or_404(Book, id=book_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Get all meetings for this book in this club
    meetings = (
        Meeting.objects.filter(
            book_club=book_club,
            book=book,
        )
        .select_related("in_charge_user")
        .order_by("-meeting_at")
    )

    # Get all ratings for this book in this club
    all_ratings = (
        BookClubRating.objects.filter(
            book_club=book_club,
            book=book,
        )
        .select_related("rated_by_user")
        .order_by("-created_at")
    )

    # Calculate average rating
    ratings_with_values = [r for r in all_ratings if r.rating is not None]
    average_rating = None
    if ratings_with_values:
        total = sum(r.rating for r in ratings_with_values)
        average_rating = total / len(ratings_with_values)

    # Check if current user has rated
    user_rating = all_ratings.filter(rated_by_user=request.user).first()

    # Get polls where this book appeared
    poll_options = (
        BookClubPollOption.objects.filter(
            book=book,
            poll__book_club=book_club,
        )
        .select_related("poll")
        .order_by("-poll__poll_closes_at")
    )

    # Get the most recent meeting (for rating form context)
    most_recent_meeting = meetings.first()

    return TemplateResponse(
        request,
        "core/book_detail.html",
        {
            "book_club": book_club,
            "book": book,
            "is_admin": membership.is_admin,
            "meetings": meetings,
            "all_ratings": all_ratings,
            "average_rating": average_rating,
            "user_rating": user_rating,
            "poll_options": poll_options,
            "most_recent_meeting": most_recent_meeting,
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def rate_book_view(request: HttpRequest, book_club_id: str, meeting_id: str) -> HttpResponse:
    """Rate any book from a past meeting.

    This allows users to rate books they've read from any meeting (not just the current book).
    Expects a 'rating' POST parameter with a value between 0.5 and 5.0.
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

    # Create or update the rating (with meeting association)
    _rating, created = BookClubRating.objects.create_or_update_rating(
        book=meeting.book,
        book_club=book_club,
        user=request.user,  # type: ignore[arg-type]
        rating_value=rating_value,
        meeting=meeting,  # Associate with this specific meeting
    )

    if created:
        messages.success(request, f"Rated '{meeting.book.title}' {rating_value}/5!")
    else:
        messages.success(request, f"Updated your rating for '{meeting.book.title}' to {rating_value}/5!")

    # Redirect back to the referring page
    referer = request.META.get("HTTP_REFERER")
    if referer:
        return redirect(referer)
    return redirect("book_club_detail", book_club_id=book_club_id)


def _create_config_forms(
    book_club: BookClub, config: BookClubConfiguration
) -> tuple[BookClubMetadataForm, VotingPermissionConfigForm]:
    """Create configuration forms with initial data.

    Args:
        book_club: The book club being configured.
        config: The book club configuration.

    Returns:
        Tuple of (metadata_form, voting_form) with initial data.
    """
    metadata_form = BookClubMetadataForm(initial={"name": book_club.name})
    voting_form = VotingPermissionConfigForm(
        initial={
            "voting_permission_type": config.voting_permission_type,
            "voting_permission_x": config.voting_permission_x,
            "voting_permission_y": config.voting_permission_y,
            "poll_suggestor_type": config.poll_suggestor_type,
            "poll_suggestor_x": config.poll_suggestor_x,
            "cycle_enabled": config.cycle_enabled,
            "restrict_voting_bad_standing": config.restrict_voting_bad_standing,
            "restrict_suggesting_bad_standing": config.restrict_suggesting_bad_standing,
        }
    )
    return metadata_form, voting_form


def _handle_metadata_form_submission(request: HttpRequest, book_club: BookClub) -> HttpResponse | None:
    """Handle book club metadata form submission.

    Args:
        request: The HTTP request.
        book_club: The book club being configured.

    Returns:
        HttpResponse redirect if form is valid, None otherwise.
    """
    metadata_form = BookClubMetadataForm(request.POST)

    if metadata_form.is_valid():
        old_name = book_club.name
        new_name = metadata_form.cleaned_data["name"]

        # Only update and create activity if name actually changed
        if old_name != new_name:
            book_club.name = new_name
            book_club.save()

            # Log activity
            action.send(
                request.user,  # type: ignore[arg-type]
                verb=f'renamed book club "{new_name}" from "{old_name}"',
                action_object=book_club,
            )

            messages.success(request, f'Book club renamed to "{new_name}"!')
        else:
            messages.info(request, "No changes made to book club name.")

        return redirect("book_club_detail", book_club_id=book_club.id)

    return None


def _handle_voting_config_form_submission(
    request: HttpRequest, book_club: BookClub, config: BookClubConfiguration
) -> HttpResponse | None:
    """Handle voting configuration form submission.

    Args:
        request: The HTTP request.
        book_club: The book club being configured.
        config: The book club configuration.

    Returns:
        HttpResponse redirect if form is valid, None otherwise.
    """
    voting_form = VotingPermissionConfigForm(request.POST)

    if voting_form.is_valid():
        # Update the configuration
        config.voting_permission_type = voting_form.cleaned_data["voting_permission_type"]
        config.voting_permission_x = voting_form.cleaned_data.get("voting_permission_x")
        config.voting_permission_y = voting_form.cleaned_data.get("voting_permission_y")
        config.poll_suggestor_type = voting_form.cleaned_data["poll_suggestor_type"]
        config.poll_suggestor_x = voting_form.cleaned_data.get("poll_suggestor_x")
        cycle_enabled = voting_form.cleaned_data.get("cycle_enabled", False)
        config.restrict_voting_bad_standing = voting_form.cleaned_data.get("restrict_voting_bad_standing", False)
        config.restrict_suggesting_bad_standing = voting_form.cleaned_data.get(
            "restrict_suggesting_bad_standing", False
        )

        # Clear X and Y if not using read_x_of_y type
        if config.voting_permission_type != BookClubConfiguration.VotingPermissionType.READ_X_OF_Y:
            config.voting_permission_x = None
            config.voting_permission_y = None

        # Clear X if not using pick_x type
        if config.poll_suggestor_type != BookClubConfiguration.PollSuggestorType.PICK_X:
            config.poll_suggestor_x = None

        # Handle cycle enable/disable
        if cycle_enabled and not config.cycle_enabled:
            # Enabling cycle for the first time
            config.enable_cycle(enabled_by=request.user)  # type: ignore[arg-type]
        elif not cycle_enabled and config.cycle_enabled:
            # Disabling cycle
            config.disable_cycle(disabled_by=request.user)  # type: ignore[arg-type]

        config.save()
        messages.success(request, "Book club configuration updated successfully!")
        return redirect("book_club_detail", book_club_id=book_club.id)

    return None


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def book_club_config_view(request: HttpRequest, book_club_id: str) -> TemplateResponse | HttpResponse:
    """View for configuring book club metadata and voting permissions.

    GET: Display the configuration forms with current settings.
    POST: Update the metadata or configuration with new settings.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    config = book_club.get_configuration()

    if not config:
        # Create default configuration if it doesn't exist
        config = BookClubConfiguration.objects.create(book_club=book_club)

    if request.method == "POST":
        # Determine which form was submitted and handle accordingly
        if "save_metadata" in request.POST:
            response = _handle_metadata_form_submission(request, book_club)
            if response:
                return response
            # If validation failed, recreate forms to show errors
            metadata_form = BookClubMetadataForm(request.POST)
            _, voting_form = _create_config_forms(book_club, config)

        elif "save_voting_config" in request.POST:
            response = _handle_voting_config_form_submission(request, book_club, config)
            if response:
                return response
            # If validation failed, recreate forms to show errors
            metadata_form, _ = _create_config_forms(book_club, config)
            voting_form = VotingPermissionConfigForm(request.POST)

        else:
            # No valid form identifier found, re-render with initial forms
            metadata_form, voting_form = _create_config_forms(book_club, config)
    else:
        # GET request - create forms with initial data
        metadata_form, voting_form = _create_config_forms(book_club, config)

    return TemplateResponse(
        request,
        "core/book_club_config.html",
        {
            "book_club": book_club,
            "metadata_form": metadata_form,
            "voting_form": voting_form,
            "config": config,
        },
    )


@require_POST
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def cycle_remove_member_view(request: HttpRequest, book_club_id: str, membership_id: str) -> HttpResponse:
    """Remove a member from the active book club cycle.

    Requires admin permission. Redirects back to book club detail page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, id=membership_id, book_club=book_club)

    # Get the active cycle
    active_cycle = book_club.get_active_cycle()
    if not active_cycle:
        messages.error(request, "No active cycle found.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    try:
        active_cycle.remove_member(membership, removed_by=request.user)  # type: ignore[arg-type]
        messages.success(request, f"Removed {membership.user.username} from the cycle.")
    except (ValueError, PermissionError) as e:
        messages.error(request, str(e))

    return redirect("book_club_detail", book_club_id=book_club_id)


@require_POST
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def cycle_reset_view(request: HttpRequest, book_club_id: str) -> HttpResponse:
    """Reset the book club cycle.

    Ends the current cycle and starts a new one with all members in-cycle.
    Requires admin permission. Redirects back to book club detail page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    try:
        new_cycle = book_club.reset_cycle(performed_by=request.user)  # type: ignore[arg-type]
        messages.success(request, f"Cycle reset successfully! Starting Cycle #{new_cycle.cycle_number}.")
    except (ValueError, PermissionError) as e:
        messages.error(request, str(e))

    return redirect("book_club_detail", book_club_id=book_club_id)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def cycle_membership_update_view(request: HttpRequest, book_club_id: str, membership_id: str) -> TemplateResponse:
    """Update a member's cycle status to explicit in_cycle state.

    Requires admin permission. Expects JSON body with {"in_cycle": true/false}.
    Returns full members tab for datastar merging.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, id=membership_id, book_club=book_club)
    current_user_membership = get_object_or_404(
        BookClubMembership,
        user=request.user,
        book_club=book_club,
    )

    # Parse JSON body
    try:
        data = json.loads(request.body)
        in_cycle = data.get("in_cycle")

        if in_cycle is None:
            messages.error(request, "Missing 'in_cycle' field in request body.")
        elif not isinstance(in_cycle, bool):
            messages.error(request, "'in_cycle' must be a boolean value.")
        else:
            # Get the active cycle
            active_cycle = book_club.get_active_cycle()
            if not active_cycle:
                messages.error(request, "No active cycle found.")
            else:
                try:
                    # Get current cycle membership state
                    cycle_membership = active_cycle.cycle_memberships.filter(membership=membership).first()
                    current_state = cycle_membership.is_in_cycle if cycle_membership else False

                    # Update to desired state (idempotent)
                    if in_cycle and not current_state:
                        active_cycle.add_member_to_cycle(membership, added_by=request.user)  # type: ignore[arg-type]
                    elif not in_cycle and current_state:
                        active_cycle.remove_member(membership, removed_by=request.user)  # type: ignore[arg-type]
                    # else: already in desired state, no-op
                except (ValueError, PermissionError) as e:
                    messages.error(request, str(e))

    except json.JSONDecodeError:
        messages.error(request, "Invalid JSON in request body.")

    # Return full members tab view for datastar merging
    context = book_club.get_detail_context(request, current_user_membership)
    context["active_tab"] = "members"

    # Add cycle status to members
    members = list(BookClubMembership.objects.for_book_club(book_club))
    active_cycle = book_club.get_active_cycle()
    context["in_cycle_count"] = _add_cycle_status_to_members(members, active_cycle)
    context["members"] = members
    context["add_member_form"] = AddMemberForm()
    context["status_choices"] = BookClubMembership.Status
    return TemplateResponse(request, "core/book_club_tabs/_members_content.html", context)


def _add_cycle_status_to_members(members: list[BookClubMembership], active_cycle: BookClubCycle | None) -> int:
    """Add cycle status to member objects and return count of in-cycle members.

    Args:
        members: List of BookClubMembership objects to annotate.
        active_cycle: The active cycle, if any.

    Returns:
        Number of members currently in cycle.
    """
    if not active_cycle:
        for member in members:
            member.is_in_cycle = False
        return 0

    # Get cycle memberships
    cycle_memberships = {
        cm.membership_id: cm for cm in active_cycle.cycle_memberships.all().select_related("membership")
    }

    in_cycle_count = 0
    for member in members:
        cycle_membership = cycle_memberships.get(member.id)
        member.is_in_cycle = cycle_membership.is_in_cycle if cycle_membership else False
        if member.is_in_cycle:
            in_cycle_count += 1

    return in_cycle_count


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_members_view(request: HttpRequest, book_club_id: str) -> HttpResponseForbidden | TemplateResponse:
    """Handle Members tab with full management interface.

    GET: Display members list with management UI for admins
    POST: Add new member (admin only)
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )
    is_admin = membership.is_admin

    if request.method == "POST":
        # Admin-only check
        if not is_admin:
            return HttpResponseForbidden("Admin permission required")

        # Add member logic (from add_member_view)
        form = AddMemberForm(request.POST, book_club=book_club)
        if form.is_valid():
            user = form.cleaned_data["username"]
            book_club.add_member(user, is_admin=False, added_by_user=request.user)  # type: ignore[arg-type]
            messages.success(request, f"{user.username} added to the book club!")

        # Return partial update for datastar
        context = book_club.get_detail_context(request, membership)
        context["active_tab"] = "members"

        # Add cycle status to members
        members = list(BookClubMembership.objects.for_book_club(book_club))
        active_cycle = book_club.get_active_cycle()
        context["in_cycle_count"] = _add_cycle_status_to_members(members, active_cycle)
        context["members"] = members
        context["add_member_form"] = form
        context["status_choices"] = BookClubMembership.Status
        return TemplateResponse(request, "core/book_club_tabs/_members_content.html", context)

    # GET request - show members tab
    context = book_club.get_detail_context(request, membership)
    context["active_tab"] = "members"

    # Override members with full membership objects (needed for admin actions)
    members = list(BookClubMembership.objects.for_book_club(book_club))

    # Add cycle status to each member
    active_cycle = book_club.get_active_cycle()
    context["in_cycle_count"] = _add_cycle_status_to_members(members, active_cycle)
    context["members"] = members

    # Add admin-specific context
    if is_admin:
        context["add_member_form"] = AddMemberForm()
        context["status_choices"] = BookClubMembership.Status

    return TemplateResponse(request, "core/book_club_tabs/_members_content.html", context)


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def book_add_view(request: HttpRequest, book_club_id: str) -> HttpResponse:
    """Handle adding a book directly to the club library."""
    book_club = get_object_or_404(BookClub, id=book_club_id)

    if request.method == "POST":
        form = BookForm(request.POST)
        if form.is_valid():
            book = Book.objects.create(
                title=form.cleaned_data["title"],
                author=form.cleaned_data["author"],
                url=form.cleaned_data["url"],
            )
            # Create history entry to associate book with club
            BookClubCurrentBookHistory.objects.create(
                book_club=book_club,
                book=book,
                set_by_user=request.user,
                set_from_poll=None,  # Manually added, not from a poll
            )
            messages.success(request, f"'{book.title}' has been added to the club library.")
            return redirect("book_club_detail", book_club_id=book_club.id)
    else:
        form = BookForm()

    return TemplateResponse(
        request,
        "core/book_add.html",
        {
            "book_club": book_club,
            "form": form,
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_books_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the Books tab of the book club detail page."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_meetings_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the Meetings tab of the book club detail page."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_admin_view(request: HttpRequest, book_club_id: str) -> HttpResponseForbidden | TemplateResponse:
    """Render the Admin tab of the book club detail page.

    Admin-only tab for managing current book selection and cycle management.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Admin-only check
    if not membership.is_admin:
        return HttpResponseForbidden("Admin permission required")

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)
