"""Home and profile views."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.decorators import login_required
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET

if TYPE_CHECKING:
    from django.http import HttpRequest


@require_GET
async def index_view(request: HttpRequest) -> TemplateResponse:
    """Render the main index page.

    Shows landing page for unauthenticated users and dashboard for authenticated users.
    """
    return TemplateResponse(
        request,
        "core/index.html",
        {},
    )


@require_GET
@login_required
async def profile_view(request: HttpRequest) -> TemplateResponse:
    """Render the user profile page.

    Requires authentication. Displays basic user information.
    """
    return TemplateResponse(
        request,
        "core/profile.html",
        {},
    )
