"""Template filters for showing ratings on a club's scale."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import template

if TYPE_CHECKING:
    from core.models import BookClubRating

register = template.Library()


@register.filter
def on_scale(rating: BookClubRating, club_scale: str) -> str:
    """Show a rating as a club on club_scale sees it, converted when it was made on another scale."""
    return rating.display_on_scale(club_scale)


@register.filter
def is_on_scale(rating: BookClubRating, club_scale: str) -> bool:
    """Whether a rating was made on the club's own scale (so it needs no conversion)."""
    return rating.is_on_scale(club_scale)
