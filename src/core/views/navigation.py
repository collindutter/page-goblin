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


def resolve_profile_back_navigation(
    request: HttpRequest,
    navigation_map: NavigationMap,
    default_url: str,
    default_text: str,
) -> tuple[str, str]:
    """Resolve back navigation for profile pages with optional book club context.

    Unlike resolve_back_navigation, this handles cases where the book club is optional.
    Looks for both 'from' and 'club_id' query parameters.

    Args:
        request: The HTTP request containing optional 'from' and 'club_id' query parameters.
        navigation_map: Mapping of source keys to (text_template, url_name, needs_id, fragment).
        default_url: The default URL if no valid navigation context is found.
        default_text: The default back text if no valid navigation context is found.

    Returns:
        Tuple of (back_url, back_text).
    """
    from core.models import BookClub  # noqa: PLC0415

    from_page = request.GET.get("from")
    club_id = request.GET.get("club_id")

    if not from_page or not club_id or from_page not in navigation_map:
        return default_url, default_text

    try:
        book_club = BookClub.objects.get(id=club_id)
    except BookClub.DoesNotExist, ValueError:
        return default_url, default_text

    back_text_template, url_name, needs_book_club_id, fragment = navigation_map[from_page]
    if needs_book_club_id:
        back_url = reverse(url_name, kwargs={"book_club_id": club_id}) + fragment
    else:
        back_url = reverse(url_name) + fragment

    return back_url, back_text_template.format(club_name=book_club.name)
