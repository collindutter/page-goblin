"""Global pairwise comparison views for cross-club book ranking."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.models import (
    Book,
    BookClubRating,
    GlobalBookComparison,
    GlobalBookRanking,
    GlobalComparisonSession,
)

if TYPE_CHECKING:
    from uuid import UUID

    from django.http import HttpRequest, HttpResponse


@require_http_methods(["GET", "POST"])
@login_required
def global_comparison_view(request: HttpRequest) -> HttpResponse:
    """Main global comparison interface for ranking books across all clubs.

    GET: Show current comparison prompt or ranking if complete.
    POST: Record comparison result and show next.
    """
    # Get user's current global ranking
    rankings = GlobalBookRanking.objects.get_user_ranking(request.user)

    # Get all books user has rated across all clubs (with an actual rating, not "didn't read")
    rated_book_ids = set(
        BookClubRating.objects.filter(
            rated_by_user=request.user,
            rating__isnull=False,
        ).values_list("book_id", flat=True)
    )
    ranked_book_ids = {r.book_id for r in rankings}
    unranked_book_ids = rated_book_ids - ranked_book_ids

    # Get unranked books as objects with their club info
    unranked_books = list(Book.objects.filter(id__in=unranked_book_ids).select_related("book_club"))

    # Check for active comparison session
    session = GlobalComparisonSession.objects.filter(
        user=request.user,
        completed_at__isnull=True,
    ).first()

    if request.method == "POST":
        winner_id = request.POST.get("winner")
        loser_id = request.POST.get("loser")

        if winner_id and loser_id:
            winner = get_object_or_404(Book, id=winner_id)
            loser = get_object_or_404(Book, id=loser_id)

            # Record the comparison
            GlobalBookComparison.objects.record_comparison(
                user=request.user,
                winner=winner,
                loser=loser,
            )

            if session:
                more_needed = session.record_result(preferred_new_book=(str(winner.id) == str(session.book_to_rank_id)))
                if not more_needed:
                    session.completed_at = timezone.now()
                    session.save()
                    GlobalBookRanking.objects.rebuild_from_comparisons(request.user)
                    messages.success(request, f"'{session.book_to_rank.title}' has been ranked!")
                    return redirect("global_comparison")

        # Refresh data after POST
        rankings = GlobalBookRanking.objects.get_user_ranking(request.user)
        session = GlobalComparisonSession.objects.filter(
            user=request.user,
            completed_at__isnull=True,
        ).first()

    # Build context
    context = {
        "rankings": rankings,
        "unranked_books": unranked_books,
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

    return TemplateResponse(request, "core/global_comparison.html", context)


@require_POST
@login_required
def start_global_comparison_session_view(
    request: HttpRequest,
    book_id: UUID,
) -> HttpResponse:
    """Start a global comparison session for a specific book."""
    book = get_object_or_404(Book, id=book_id)

    # Check user hasn't already ranked this book globally
    if GlobalBookRanking.objects.filter(user=request.user, book=book).exists():
        messages.info(request, f"'{book.title}' is already in your global ranking.")
        return redirect("global_comparison")

    # Cancel any existing session
    GlobalComparisonSession.objects.filter(
        user=request.user,
        completed_at__isnull=True,
    ).update(completed_at=timezone.now())

    # Get current ranking length for initial bounds
    ranking_count = GlobalBookRanking.objects.filter(user=request.user).count()

    if ranking_count == 0:
        # First book - no comparisons needed
        GlobalBookRanking.objects.create(
            user=request.user,
            book=book,
            position=1,
        )
        messages.success(request, f"'{book.title}' is now #1 in your global ranking!")
        return redirect("global_comparison")

    # Create new session
    GlobalComparisonSession.objects.create(
        user=request.user,
        book_to_rank=book,
        search_state={"low": 0, "high": ranking_count - 1},
    )

    return redirect("global_comparison")


@require_GET
@login_required
def global_user_ranking_view(request: HttpRequest) -> HttpResponse:
    """Display user's complete global book ranking."""
    rankings = GlobalBookRanking.objects.get_user_ranking(request.user)

    return TemplateResponse(
        request,
        "core/global_user_ranking.html",
        {
            "rankings": rankings,
        },
    )


@require_POST
@login_required
def cancel_global_comparison_session_view(request: HttpRequest) -> HttpResponse:
    """Cancel an active global comparison session and discard comparisons made during it."""
    # Get active session
    session = GlobalComparisonSession.objects.filter(
        user=request.user,
        completed_at__isnull=True,
    ).first()

    if not session:
        messages.info(request, "No active ranking session to cancel.")
        return redirect("global_comparison")

    book_title = session.book_to_rank.title

    # Delete comparisons made during this session for the book being ranked
    GlobalBookComparison.objects.filter(
        Q(winner=session.book_to_rank) | Q(loser=session.book_to_rank),
        user=request.user,
        compared_at__gte=session.created_at,
    ).delete()

    # Delete the session
    session.delete()

    messages.info(request, f"Ranking of '{book_title}' cancelled. Comparisons discarded.")
    return redirect("global_comparison")
