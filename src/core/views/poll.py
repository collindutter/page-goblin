"""Poll creation and management views."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.decorators import require_book_club_admin, require_book_club_member
from core.forms import PollCreateForm, PollOptionForm
from core.models import Book, BookClubPoll, BookClubPollOption

logger = logging.getLogger("django")

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


@require_http_methods(["GET", "POST"])
@login_required
@require_book_club_admin
def poll_create_view(request: HttpRequest, _book_club_id: str) -> HttpResponse:
    """Render and handle poll creation form.

    GET: Display the simple poll creation form
    POST: Create the poll and redirect to poll management page

    Poll options are added separately on the poll management page.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    membership = request.membership  # type: ignore[attr-defined]
    user = membership.user

    if request.method == "POST":
        form = PollCreateForm(request.POST)

        if form.is_valid():
            # Create poll without options
            poll = BookClubPoll.objects.create(
                book_club=book_club,
                owned_by_user=user,
                voting_type=form.cleaned_data["voting_type"],
                poll_closes_at=form.cleaned_data["poll_closes_at"],
            )

            messages.success(request, "Poll created! Now add book options.")
            return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)

        return TemplateResponse(
            request,
            "core/poll_create.html",
            {
                "form": form,
                "book_club": book_club,
            },
        )

    # GET request - show initial form with default close time
    # Default to tomorrow at the next hour (in user's timezone)
    now = timezone.now()
    tomorrow = now + timedelta(days=1)
    # Round up to the next hour
    next_hour = tomorrow.replace(minute=0, second=0, microsecond=0)
    if tomorrow.minute > 0 or tomorrow.second > 0:
        next_hour += timedelta(hours=1)

    return TemplateResponse(
        request,
        "core/poll_create.html",
        {
            "form": PollCreateForm(initial={"poll_closes_at": next_hour}),
            "book_club": book_club,
        },
    )


@require_GET
@login_required
@require_book_club_admin  # type: ignore[arg-type]
def poll_manage_view(request: HttpRequest, _book_club_id: str, poll_id: str) -> HttpResponse:
    """Render the poll management page for adding/managing options.

    Shows poll information and interface to add book options.
    Only accessible to admins of the book club.
    """
    book_club = request.book_club  # type: ignore[attr-defined]

    # Get the poll with prefetched options
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    return TemplateResponse(
        request,
        "core/poll_manage.html",
        {
            "book_club": book_club,
            "poll": poll,
            "option_form": PollOptionForm(),
        },
    )


@require_POST
@login_required
@require_book_club_admin  # type: ignore[arg-type]
def add_poll_option_view(request: HttpRequest, _book_club_id: str, poll_id: str) -> HttpResponse:
    """Handle adding a poll option via datastar.

    Validates the form, creates the book and poll option, and returns
    an updated options list fragment with a cleared form.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    form = PollOptionForm(request.POST)

    # Get the poll with prefetched options
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    if form.is_valid():
        # Get the next option index
        existing_options = poll.options.all()
        next_index = existing_options.count() + 1

        # Create book and poll option
        book = Book.objects.create(
            title=form.cleaned_data["title"],
            author=form.cleaned_data["author"],
        )
        BookClubPollOption.objects.create(
            poll=poll,
            book=book,
            option_index=next_index,
        )
        messages.success(request, f"Added '{book.title}' to the poll!")

        # Clear the form for next entry
        form = PollOptionForm()

        # Refetch the poll to get the updated options list
        poll = get_object_or_404(
            BookClubPoll.objects.with_options(),
            id=poll_id,
            book_club=book_club,
        )

    # Render options-list partial
    context = {
        "book_club": book_club,
        "poll": poll,
        "option_form": form,
    }

    return TemplateResponse(request, "core/poll_manage.html#options-list", context)


@require_GET
@login_required
@require_book_club_member  # type: ignore[arg-type]
def poll_detail_view(request: HttpRequest, _book_club_id: str, poll_id: str) -> HttpResponse:
    """Render the poll detail page with all book options.

    Shows poll information, all book options, and voting interface.
    Only accessible to members of the book club.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    membership = request.membership  # type: ignore[attr-defined]

    # Get the poll with prefetched options
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    return TemplateResponse(
        request,
        "core/poll_detail.html",
        {
            "book_club": book_club,
            "poll": poll,
            "is_admin": membership.is_admin,
        },
    )
