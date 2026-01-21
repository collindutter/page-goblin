"""API views for AJAX endpoints."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import httpx
from datastar_py.django import ServerSentEventGenerator as SSE
from datastar_py.django import read_signals
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.views.decorators.http import require_GET

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = logging.getLogger(__name__)

# Open Library API configuration
OPEN_LIBRARY_SEARCH_URL = "https://openlibrary.org/search.json"
OPEN_LIBRARY_FIELDS = "key,title,author_name,first_publish_year,cover_i,number_of_pages_median"
OPEN_LIBRARY_TIMEOUT = 5.0  # seconds
MAX_SEARCH_RESULTS = 8
MIN_QUERY_LENGTH = 2


def _build_cover_url(cover_id: int | None) -> str:
    """Build Open Library cover URL from cover ID."""
    if not cover_id:
        return ""
    return f"https://covers.openlibrary.org/b/id/{cover_id}-S.jpg"


def _transform_search_result(doc: dict[str, Any]) -> dict[str, Any]:
    """Transform an Open Library search result to our format."""
    # Get first author if available
    authors = doc.get("author_name", [])
    author = authors[0] if authors else ""

    cover_id = doc.get("cover_i")

    return {
        "title": doc.get("title", ""),
        "author": author,
        "first_publish_year": doc.get("first_publish_year"),
        "cover_id": cover_id,
        "cover_url": _build_cover_url(cover_id),
        "page_count": doc.get("number_of_pages_median"),
        "open_library_key": doc.get("key", ""),
    }


def _search_open_library(query: str) -> list[dict[str, Any]]:
    """Search Open Library and return transformed results."""
    with httpx.Client(timeout=OPEN_LIBRARY_TIMEOUT) as client:
        response = client.get(
            OPEN_LIBRARY_SEARCH_URL,
            params={
                "q": query,
                "fields": OPEN_LIBRARY_FIELDS,
                "limit": MAX_SEARCH_RESULTS,
            },
            headers={
                "User-Agent": "PageGoblin/1.0 (Book Club App; https://github.com/ethanharlig/page-goblin)",
            },
        )
        response.raise_for_status()
        data = response.json()

    docs = data.get("docs", [])
    return [_transform_search_result(doc) for doc in docs]


@login_required
@require_GET
def book_search_view(request: HttpRequest) -> HttpResponse:
    """Search Open Library for books.

    Returns SSE response with signals for Datastar integration.

    Args:
        request: HTTP request with bookQuery in datastar signals.

    Returns:
        SSE response that updates bookResults and isSearching signals.
    """
    # Read bookQuery from datastar signals (sent in datastar header)
    signals = read_signals(request)
    query = signals.get("bookQuery", "").strip()

    # Validate query length
    if len(query) < MIN_QUERY_LENGTH:
        sse_content = SSE.patch_signals({"bookResults": [], "isSearching": False})
        return HttpResponse(sse_content, content_type="text/event-stream")

    try:
        results = _search_open_library(query)
        sse_content = SSE.patch_signals({"bookResults": results, "isSearching": False})
        return HttpResponse(sse_content, content_type="text/event-stream")

    except httpx.TimeoutException:
        logger.warning("Open Library search timed out for query: %s", query)
        sse_content = SSE.patch_signals({"bookResults": [], "isSearching": False})
        return HttpResponse(sse_content, content_type="text/event-stream")

    except httpx.HTTPStatusError as e:
        logger.warning("Open Library search failed with status %s for query: %s", e.response.status_code, query)
        sse_content = SSE.patch_signals({"bookResults": [], "isSearching": False})
        return HttpResponse(sse_content, content_type="text/event-stream")

    except Exception:
        logger.exception("Unexpected error during Open Library search for query: %s", query)
        sse_content = SSE.patch_signals({"bookResults": [], "isSearching": False})
        return HttpResponse(sse_content, content_type="text/event-stream")
