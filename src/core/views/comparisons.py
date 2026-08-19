"""Pairwise comparison views for book ranking."""

from __future__ import annotations

from typing import TYPE_CHECKING

import posthog
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.decorators import permission_required
from core.models import (
    Book,
    BookClub,
    BookClubMembership,
    BookClubRating,
    BookComparison,
    BookRanking,
    ComparisonSession,
)

if TYPE_CHECKING:
    from uuid import UUID

    from django.http import HttpRequest, HttpResponse


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def comparison_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Main comparison interface for ranking books.

    GET: Show current comparison prompt or ranking if complete.
    POST: Record comparison result and show next.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    # Get user's current ranking
    rankings = BookRanking.objects.get_user_ranking(request.user, book_club)

    # Get books user has rated (with an actual rating, not "didn't read")
    rated_book_ids = set(
        BookClubRating.objects.filter(
            book_club=book_club,
            rated_by_user=request.user,
            rating__isnull=False,
        ).values_list("book_id", flat=True)
    )
    ranked_book_ids = {r.book_id for r in rankings}
    unranked_book_ids = rated_book_ids - ranked_book_ids

    # Fetch rating dates for sorting (most recently rated first)
    rating_dates = dict(
        BookClubRating.objects.filter(
            book_club=book_club,
            rated_by_user=request.user,
            book_id__in=unranked_book_ids,
        ).values_list("book_id", "created_at")
    )

    # Get unranked books sorted by rating date (most recent first)
    unranked_books = list(Book.objects.filter(id__in=unranked_book_ids))
    unranked_books.sort(key=lambda b: rating_dates.get(b.id, timezone.now()), reverse=True)

    # Check if current book exists and if user has rated it
    current_book = book_club.current_book
    current_book_rated = False
    current_book_ranked = False
    if current_book:
        current_book_rated = current_book.id in rated_book_ids
        current_book_ranked = current_book.id in ranked_book_ids

    # Check for active comparison session
    session = ComparisonSession.objects.filter(
        user=request.user,
        book_club=book_club,
        completed_at__isnull=True,
    ).first()

    if request.method == "POST":
        winner_id = request.POST.get("winner")
        loser_id = request.POST.get("loser")

        if winner_id and loser_id:
            winner = get_object_or_404(Book, id=winner_id)
            loser = get_object_or_404(Book, id=loser_id)

            # Record the comparison
            BookComparison.objects.record_comparison(
                user=request.user,
                book_club=book_club,
                winner=winner,
                loser=loser,
            )

            if session:
                more_needed = session.record_result(preferred_new_book=(str(winner.id) == str(session.book_to_rank_id)))
                if not more_needed:
                    session.completed_at = timezone.now()
                    session.save()
                    BookRanking.objects.insert_at_position(
                        request.user, book_club, session.book_to_rank, session.get_final_position()
                    )

                    # Track book comparison completed
                    with posthog.new_context():
                        posthog.identify_context(str(request.user.id))
                        posthog.capture(
                            "book_comparison_completed",
                            properties={
                                "book_club_id": str(book_club.id),
                                "book_club_name": book_club.name,
                                "book_id": str(session.book_to_rank.id),
                                "book_title": session.book_to_rank.title,
                            },
                        )

                    messages.success(request, f"'{session.book_to_rank.title}' has been ranked!")
                    return redirect("comparison", book_club_id=book_club_id)

        # Refresh data after POST
        rankings = BookRanking.objects.get_user_ranking(request.user, book_club)
        session = ComparisonSession.objects.filter(
            user=request.user,
            book_club=book_club,
            completed_at__isnull=True,
        ).first()

    # Build context
    context = {
        "book_club": book_club,
        "is_admin": membership.is_admin,
        "rankings": rankings,
        "unranked_books": unranked_books,
        "current_book": current_book,
        "current_book_rated": current_book_rated,
        "current_book_ranked": current_book_ranked,
        "comparison": None,
        "book_to_rank": session.book_to_rank if session else None,
    }

    if session:
        comparison_book = session.get_next_comparison_book()
        if comparison_book:
            context["comparison"] = {
                "book_a": session.book_to_rank,
                "book_b": comparison_book,
            }

    return TemplateResponse(request, "core/comparison.html", context)


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def start_comparison_session_view(
    request: HttpRequest,
    book_club_id: UUID,
    book_id: UUID,
) -> HttpResponse:
    """Start a comparison session for a specific book."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    book = get_object_or_404(Book, id=book_id)

    # Check user hasn't already ranked this book
    if BookRanking.objects.filter(user=request.user, book_club=book_club, book=book).exists():
        messages.info(request, f"'{book.title}' is already in your ranking.")
        return redirect("comparison", book_club_id=book_club_id)

    # Cancel any existing session
    ComparisonSession.objects.filter(
        user=request.user,
        book_club=book_club,
        completed_at__isnull=True,
    ).update(completed_at=timezone.now())

    # Get current ranking length for initial bounds
    ranking_count = BookRanking.objects.filter(user=request.user, book_club=book_club).count()

    if ranking_count == 0:
        # First book - no comparisons needed
        BookRanking.objects.create(
            user=request.user,
            book_club=book_club,
            book=book,
            position=1,
        )
        messages.success(request, f"'{book.title}' is now #1 in your ranking!")
        return redirect("comparison", book_club_id=book_club_id)

    # Create new session
    ComparisonSession.objects.create(
        user=request.user,
        book_club=book_club,
        book_to_rank=book,
        search_state={"low": 0, "high": ranking_count - 1},
    )

    return redirect("comparison", book_club_id=book_club_id)


@require_http_methods(["DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def ranking_entry_view(request: HttpRequest, book_club_id: UUID, book_id: UUID) -> HttpResponse:
    """Remove a book from the current user's ranking.

    The book's rated status is untouched, so it reappears in the "Books to
    Rank" list on the compare page and can be ranked again from scratch.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    book = get_object_or_404(Book, id=book_id)

    if not BookRanking.objects.filter(user=request.user, book_club=book_club, book=book).exists():
        messages.info(request, f"'{book.title}' is not in your ranking.")
        return redirect("comparison", book_club_id=book_club_id)

    result = BookRanking.objects.remove_book(request.user, book_club, book)

    # Track ranking removal
    with posthog.new_context():
        posthog.identify_context(str(request.user.id))
        posthog.capture(
            "book_ranking_removed",
            properties={
                "book_club_id": str(book_club.id),
                "book_club_name": book_club.name,
                "book_id": str(book.id),
                "book_title": book.title,
            },
        )

    messages.success(request, f"'{book.title}' removed from your ranking. Rank it again below.")
    if result.cancelled_session_book_title:
        messages.info(
            request,
            f"Your in-progress ranking of '{result.cancelled_session_book_title}' was cancelled and will need to "
            "be restarted.",
        )

    return redirect("comparison", book_club_id=book_club_id)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def user_ranking_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Display user's complete book ranking for a book club."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    rankings = BookRanking.objects.get_user_ranking(request.user, book_club)

    return TemplateResponse(
        request,
        "core/user_ranking.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "rankings": rankings,
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def cancel_comparison_session_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Cancel an active comparison session and discard comparisons made during it."""
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Get active session
    session = ComparisonSession.objects.filter(
        user=request.user,
        book_club=book_club,
        completed_at__isnull=True,
    ).first()

    if not session:
        messages.info(request, "No active ranking session to cancel.")
        return redirect("comparison", book_club_id=book_club_id)

    book_title = session.book_to_rank.title

    # Delete comparisons made during this session for the book being ranked
    BookComparison.objects.filter(
        Q(winner=session.book_to_rank) | Q(loser=session.book_to_rank),
        user=request.user,
        book_club=book_club,
        compared_at__gte=session.created_at,
    ).delete()

    # Delete the session
    session.delete()

    messages.info(request, f"Ranking of '{book_title}' cancelled. Comparisons discarded.")
    return redirect("comparison", book_club_id=book_club_id)
