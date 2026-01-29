"""Navigation helper utilities for back button functionality."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import BookClub

# Minimum history entries needed to get a "previous" page (current + previous)
MIN_HISTORY_FOR_BACK = 2

# Mapping: view_name -> (back_text_template, needs_book_club_context)
# {club_name} in back_text_template is replaced with the book club name when available
BACK_TEXT_MAPPING: dict[str, tuple[str, bool]] = {
    "book_club_detail": ("{club_name}", True),
    "book_club_books_list": ("Reading History", True),
    "meeting_list": ("Meeting History", True),
    "meeting_proposal_list": ("Proposal History", True),
    "poll_list": ("Poll History", True),
    "user_ranking": ("My Ranking", True),
    "global_user_ranking": ("My Global Ranking", False),
    "comparison": ("Compare Books", True),
    "global_comparison": ("Global Ranking", False),
    "user_ratings": ("My Ratings", False),
}


def get_back_navigation(
    request: HttpRequest,
    book_club: BookClub | None = None,
    default_url: str | None = None,
    default_text: str = "Back",
) -> tuple[str, str]:
    """Get back URL and text from navigation history.

    Looks at the previous page in the user's navigation history (stored in session
    by NavigationHistoryMiddleware) and returns an appropriate back URL and text.

    Args:
        request: The current HTTP request.
        book_club: Optional book club for context-aware back text.
        default_url: URL to use if no history available.
        default_text: Text to use if no history available or view not in mapping.

    Returns:
        A tuple of (back_url, back_text).
    """
    history: list[dict[str, str]] = getattr(request, "navigation_history", [])

    if len(history) >= MIN_HISTORY_FOR_BACK:
        prev = history[-2]
        back_url = prev["path"]
        view_name = prev["view_name"]

        if view_name in BACK_TEXT_MAPPING:
            text_template, _ = BACK_TEXT_MAPPING[view_name]
            if "{club_name}" in text_template and book_club:
                back_text = text_template.format(club_name=book_club.name)
            else:
                back_text = text_template
            return back_url, back_text

        # View not in mapping - use URL but keep default text or club name
        if book_club:
            return back_url, book_club.name
        return back_url, default_text

    # No history - use defaults
    return default_url or "/", default_text
