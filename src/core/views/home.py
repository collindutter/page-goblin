"""Home and profile views."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.forms import UserProfileForm
from core.models import BookClubRating

if TYPE_CHECKING:
    from django.http import HttpRequest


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


@require_http_methods(["GET", "POST"])
@login_required
def profile_view(request: HttpRequest) -> TemplateResponse:
    """Render the user profile page and handle profile updates.

    GET: Display user profile with editable form for first/last name.
    POST: Process form submission and update user profile.

    Returns a full page on GET or partial update on POST via Datastar.
    """
    if request.method == "POST":
        form = UserProfileForm(request.POST)
        if form.is_valid():
            # Update user's first and last name
            request.user.first_name = form.cleaned_data["first_name"]
            request.user.last_name = form.cleaned_data["last_name"]
            request.user.save()
            messages.success(request, "Profile updated successfully!")

            # Return partial update for the profile info section
            return TemplateResponse(
                request,
                "core/profile.html",
                {
                    "form": form,
                },
            )

        # Form has errors - return partial with error messages
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))

        return TemplateResponse(
            request,
            "core/profile.html",
            {
                "form": form,
            },
        )

    # GET request - show the form with current values
    form = UserProfileForm(
        initial={
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
        }
    )

    return TemplateResponse(
        request,
        "core/profile.html",
        {
            "form": form,
        },
    )


@require_POST
def set_timezone_view(_request: HttpRequest) -> HttpResponse:
    """Handle timezone setting from client-side JavaScript.

    The TimezoneMiddleware handles storing the timezone in the session.
    This view just returns a success response.
    """
    return HttpResponse(status=204)


@require_GET
@login_required
def user_ratings_view(request: HttpRequest) -> TemplateResponse:
    """Render the user's ratings page showing all books they've rated across all clubs.

    Displays:
    - When the user marked the book as read (created_at)
    - What they rated it (rating)
    - What book club it was for (book_club)
    - When the meeting happened (meeting_at)
    """
    # Get all ratings for the current user, ordered by when marked as read, then by meeting date
    ratings = (
        BookClubRating.objects.filter(rated_by_user=request.user)
        .select_related(
            "meeting__book",
            "meeting__book_club",
        )
        .order_by("-created_at", "-meeting__meeting_at")
    )

    return TemplateResponse(
        request,
        "core/user_ratings.html",
        {
            "ratings": ratings,
        },
    )
