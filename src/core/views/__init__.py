"""Core application views.

Views are organized by domain:
- home.py: Landing page and profile views
- book_club.py: Book club CRUD and management views
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.shortcuts import render

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


def custom_500_view(request: HttpRequest) -> HttpResponse:
    """Custom 500 handler that provides request context to the template."""
    return render(request, "500.html", status=500)
