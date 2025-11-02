"""Core application views."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET, require_http_methods

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse

from django.shortcuts import get_object_or_404

from core.models import BookClub, BookClubConfiguration, BookClubMembership, User


@require_GET
async def index_view(request: HttpRequest) -> TemplateResponse:
    """Render the main index page.

    Shows landing page for unauthenticated users and dashboard for authenticated users.
    """
    return TemplateResponse(
        request,
        "core/index.html",
        {},
    )


@require_GET
@login_required
async def profile_view(request: HttpRequest) -> TemplateResponse:
    """Render the user profile page.

    Requires authentication. Displays basic user information.
    """
    return TemplateResponse(
        request,
        "core/profile.html",
        {},
    )


@require_GET
@login_required
def book_club_list_view(request: HttpRequest) -> TemplateResponse:
    """Render the book club list page.

    Shows all book clubs the authenticated user is a member of,
    with manage buttons for clubs where the user is an admin.
    """
    # get all book club memberships for the current user
    # note: request.user is the Django auth user, we need to match to our custom User model
    username = str(request.user)
    memberships = BookClubMembership.objects.filter(user__username=username).select_related("book_club")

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
def book_club_detail_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the book club detail page.

    Shows configuration, members, and admin information for a specific book club.
    Only accessible to members of the book club.
    """
    # get the book club with related configuration
    book_club = get_object_or_404(
        BookClub.objects.select_related("configuration"),
        id=book_club_id,
    )

    # verify user is a member of this book club
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    all_memberships = (
        BookClubMembership.objects.filter(book_club=book_club)
        .select_related("user")
        .order_by("-is_admin", "user__username")
    )

    members_data = [
        {
            "user": m.user,
            "is_admin": m.is_admin,
            "joined_at": m.created_at,
        }
        for m in all_memberships
    ]

    try:
        config = book_club.configuration  # type: ignore[attr-defined]
    except BookClub.configuration.RelatedObjectDoesNotExist:  # type: ignore[attr-defined]
        config = None

    return TemplateResponse(
        request,
        "core/book_club_detail.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "members": members_data,
            "configuration": config,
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
        # get form data
        name = request.POST.get("name", "").strip()
        meeting_frequency_days = request.POST.get("meeting_frequency_days", "").strip()

        # validate form data
        errors = {}
        meeting_frequency_days_int = 0
        if not name:
            errors["name"] = "Book club name is required."
        if not meeting_frequency_days:
            errors["meeting_frequency_days"] = "Meeting frequency is required."
        else:
            try:
                meeting_frequency_days_int = int(meeting_frequency_days)
                if meeting_frequency_days_int <= 0:
                    errors["meeting_frequency_days"] = "Meeting frequency must be a positive number."
            except ValueError:
                errors["meeting_frequency_days"] = "Meeting frequency must be a valid number."

        if not errors:
            # get or create the user in our custom User model
            username = str(request.user)
            user, _ = User.objects.get_or_create(
                username=username,
                defaults={"display_name": username},
            )

            # create the book club
            book_club = BookClub.objects.create(name=name)

            # create the configuration
            BookClubConfiguration.objects.create(
                book_club=book_club,
                meeting_frequency_days=meeting_frequency_days_int,
            )

            # make the user an admin member
            BookClubMembership.objects.create(
                user=user,
                book_club=book_club,
                is_admin=True,
            )

            messages.success(request, f"Book club '{name}' created successfully!")
            return redirect("book_club_detail", book_club_id=book_club.id)

        # if there are errors, re-render the form with errors
        return TemplateResponse(
            request,
            "core/book_club_create.html",
            {
                "errors": errors,
                "name": name,
                "meeting_frequency_days": meeting_frequency_days,
            },
        )

    # GET request - show empty form
    return TemplateResponse(
        request,
        "core/book_club_create.html",
        {},
    )
