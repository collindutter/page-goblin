"""Template tags for the Add to Home Screen steps."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import template

from core.install_tip import safari_uses_more_menu

if TYPE_CHECKING:
    from django.template.context import RequestContext

register = template.Library()


@register.simple_tag(takes_context=True)
def ios_share_behind_more_menu(context: RequestContext) -> bool:
    """Tell a template whether Safari's Share button is behind the three dots (iPhone Safari 26 and later).

    Usage: {% ios_share_behind_more_menu as share_in_more_menu %}
    """
    request = context.get("request")
    return request is not None and safari_uses_more_menu(request)
