"""Core application views.

Views are organized by domain:
- home.py: Landing page and profile views
- book_club.py: Book club CRUD and management views
"""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


def custom_500_view(request: HttpRequest) -> HttpResponse:
    """Custom 500 handler that provides request context to the template."""
    return render(request, "500.html", status=500)
