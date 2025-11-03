"""Poll creation and management views."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET, require_http_methods

from core.decorators import require_book_club_admin, require_book_club_member
from core.forms import PollCreateForm
from core.models import BookClubPoll

logger = logging.getLogger("django")

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


@require_http_methods(["GET", "POST"])
@login_required
@require_book_club_admin
def poll_create_view(request: HttpRequest, _book_club_id: str) -> HttpResponse:
    """Render and handle poll creation form.

    GET: Display the form with initial num_books field
    POST: Either show dynamic fields or create the poll

    This view implements a two-step form workflow:
    1. First POST: User submits voting type, close date, and number of books
       → Returns form with dynamic book fields
    2. Second POST: User submits all book titles and authors
       → Creates the poll and redirects to book club detail
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    membership = request.membership  # type: ignore[attr-defined]
    user = membership.user

    if request.method == "POST":
        # Check if this is the initial submission (just num_books)
        if "num_books" in request.POST and "book_1_title" not in request.POST:
            # Show form with dynamic book fields
            try:
                num_books = int(request.POST.get("num_books", 3))
                # Validate num_books is within range
                if num_books < 2 or num_books > 10:  # noqa: PLR2004
                    num_books = 3
            except ValueError:
                num_books = 3

            # Create form with initial data from step 1 (not POST data)
            # This prevents validation errors on the unfilled book fields
            form = PollCreateForm(
                num_books=num_books,
                initial={
                    "voting_type": request.POST.get("voting_type"),
                    "poll_closes_at": request.POST.get("poll_closes_at"),
                    "num_books": num_books,
                },
            )

            # Group book fields for easier template rendering
            book_fields = [
                {"number": i, "title": form[f"book_{i}_title"], "author": form[f"book_{i}_author"]}
                for i in range(1, num_books + 1)
            ]

            return TemplateResponse(
                request,
                "core/poll_create.html",
                {
                    "form": form,
                    "book_club": book_club,
                    "num_books": num_books,
                    "book_fields": book_fields,
                    "show_book_fields": True,
                },
            )

        # Full form submission with all book data
        num_books = len([k for k in request.POST if k.endswith("_title")])
        form = PollCreateForm(request.POST, num_books=num_books)

        if form.is_valid():
            # Create poll and books using manager method
            BookClubPoll.objects.create_with_books(
                book_club=book_club,
                owned_by_user=user,
                voting_type=form.cleaned_data["voting_type"],
                poll_closes_at=form.cleaned_data["poll_closes_at_utc"],
                books_data=[
                    {
                        "title": form.cleaned_data[f"book_{i}_title"],
                        "author": form.cleaned_data[f"book_{i}_author"],
                    }
                    for i in range(1, num_books + 1)
                ],
            )

            messages.success(request, f"Poll created successfully with {num_books} books!")
            return redirect("book_club_detail", book_club_id=book_club.id)

        # Form has errors - group book fields for template rendering
        book_fields = [
            {"number": i, "title": form[f"book_{i}_title"], "author": form[f"book_{i}_author"]}
            for i in range(1, num_books + 1)
        ]

        return TemplateResponse(
            request,
            "core/poll_create.html",
            {
                "form": form,
                "book_club": book_club,
                "num_books": num_books,
                "book_fields": book_fields,
                "show_book_fields": True,
            },
        )

    # GET request - show initial form
    return TemplateResponse(
        request,
        "core/poll_create.html",
        {
            "form": PollCreateForm(),
            "book_club": book_club,
            "show_book_fields": False,
        },
    )


@require_GET
@login_required
@require_book_club_member  # type: ignore[arg-type]
def poll_detail_view(request: HttpRequest, _book_club_id: str, poll_id: str) -> HttpResponse:
    """Render the poll detail page with all book options.

    Shows poll information, all book options, and voting interface.
    Only accessible to members of the book club.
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
        "core/poll_detail.html",
        {
            "book_club": book_club,
            "poll": poll,
        },
    )
