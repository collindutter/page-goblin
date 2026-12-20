"""Template helpers for PageGoblin Wrapped."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import template

if TYPE_CHECKING:
    from core.models import User
    from core.services.wrapped import ClubWrapped

register = template.Library()


@register.filter
def wr_name(user: User, wrapped: ClubWrapped) -> str:
    """What Wrapped calls a member: their first name where it's set and unique in the club."""
    return wrapped.name_for(user)
