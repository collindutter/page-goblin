"""Shared utilities for view back navigation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.urls import reverse

if TYPE_CHECKING:
    from uuid import UUID

    from django.http import HttpRequest

    from core.models import BookClub

# Type alias for navigation config: (back_text_template, url_name, needs_book_club_id, url_fragment)
NavigationConfig = tuple[str, str, bool, str]
NavigationMap = dict[str, NavigationConfig]


def resolve_back_navigation(
    request: HttpRequest,
    book_club: BookClub,
    book_club_id: UUID,
    navigation_map: NavigationMap,
    default_key: str,
) -> tuple[str, str]:
    """Resolve back navigation URL and text from query parameter.

    Args:
        request: The HTTP request containing the 'from' query parameter.
        book_club: The book club for name substitution.
        book_club_id: The book club ID for URL generation.
        navigation_map: Mapping of source keys to (text_template, url_name, needs_id, fragment).
        default_key: The default key to use if 'from' is missing or invalid.

    Returns:
        Tuple of (back_url, back_text).
    """
    from_page = request.GET.get("from", default_key)
    nav_config = navigation_map.get(from_page, navigation_map[default_key])
    back_text_template, url_name, needs_book_club_id, fragment = nav_config
    if needs_book_club_id:
        back_url = reverse(url_name, kwargs={"book_club_id": book_club_id}) + fragment
    else:
        back_url = reverse(url_name) + fragment
    return back_url, back_text_template.format(club_name=book_club.name)
