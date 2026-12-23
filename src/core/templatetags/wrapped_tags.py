"""Template helpers for PageGoblin Wrapped."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import template

from core.services.wrapped_club_personality import short_club_name

if TYPE_CHECKING:
    from core.models import User
    from core.services.wrapped import ClubWrapped

register = template.Library()


@register.filter
def wr_name(user: User, wrapped: ClubWrapped) -> str:
    """What Wrapped calls a member: their first name where it's set and unique in the club."""
    return wrapped.name_for(user)


@register.filter
def wr_club_name(name: str) -> str:
    """A club's name for a Wrapped headline: cut at a word with an ellipsis when it's very long."""
    return short_club_name(name)
