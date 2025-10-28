"""Core application views."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.http import HttpRequest
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET

if TYPE_CHECKING:
    from django.http import HttpRequest


@require_GET
async def index_view(request: HttpRequest) -> TemplateResponse:
    """Render the main index page."""
    return TemplateResponse(
        request,
        "core/index.html",
        {},
    )
