"""API views for AJAX endpoints."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx
from asgiref.sync import sync_to_async
from datastar_py.django import ServerSentEventGenerator as SSE
from datastar_py.django import datastar_response, read_signals
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET

from core.services.book_catalog import MIN_QUERY_LENGTH, search_books

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from datastar_py.sse import DatastarEvent
    from django.http import HttpRequest

logger = logging.getLogger(__name__)


@dataclass
class FormFieldIds:
    """IDs of form fields to populate with book data."""

    title: str = ""
    author: str = ""
    open_library_key: str = ""
    cover_id: str = ""
    page_count: str = ""
    first_publish_year: str = ""


def _render_search_results(
    results: list[dict[str, Any]],
    query: str,
    field_ids: FormFieldIds,
) -> str:
    """Render search results as HTML."""
    return render_to_string(
        "core/_book_search_results.html",
        {
            "results": results,
            "query": query,
            "title_input_id": field_ids.title,
            "author_input_id": field_ids.author,
            "open_library_key_input_id": field_ids.open_library_key,
            "cover_id_input_id": field_ids.cover_id,
            "page_count_input_id": field_ids.page_count,
            "first_publish_year_input_id": field_ids.first_publish_year,
        },
    )


@login_required
@require_GET
@datastar_response
async def book_search_view(request: HttpRequest) -> AsyncGenerator[DatastarEvent]:  # type: ignore[misc]
    """Search Open Library for books.

    Returns SSE response with HTML for Datastar DOM patching.

    Args:
        request: HTTP request with bookQuery in datastar signals.

    Yields:
        SSE events that patch the search results container and update signals.
    """
    # Read bookQuery from datastar signals (sent in datastar header)
    signals = read_signals(request)
    query = (signals.get("bookQuery", "") if signals else "").strip()

    # Get form field IDs from query params
    field_ids = FormFieldIds(
        title=request.GET.get("title_input_id", ""),
        author=request.GET.get("author_input_id", ""),
        open_library_key=request.GET.get("open_library_key_input_id", ""),
        cover_id=request.GET.get("cover_id_input_id", ""),
        page_count=request.GET.get("page_count_input_id", ""),
        first_publish_year=request.GET.get("first_publish_year_input_id", ""),
    )

    # Validate query length
    if len(query) < MIN_QUERY_LENGTH:
        html = await sync_to_async(_render_search_results)([], query, field_ids)
        yield SSE.patch_elements(html)
        yield SSE.patch_signals({"isSearching": False})
        return

    try:
        results = await search_books(query)
        html = await sync_to_async(_render_search_results)(results, query, field_ids)
        yield SSE.patch_elements(html)
        yield SSE.patch_signals({"isSearching": False})

    except httpx.TimeoutException:
        logger.warning("Open Library search timed out for query: %s", query)
        html = await sync_to_async(_render_search_results)([], query, field_ids)
        yield SSE.patch_elements(html)
        yield SSE.patch_signals({"isSearching": False})

    except httpx.HTTPStatusError as e:
        logger.warning("Open Library search failed with status %s for query: %s", e.response.status_code, query)
        html = await sync_to_async(_render_search_results)([], query, field_ids)
        yield SSE.patch_elements(html)
        yield SSE.patch_signals({"isSearching": False})

    except Exception:
        logger.exception("Unexpected error during Open Library search for query: %s", query)
        html = await sync_to_async(_render_search_results)([], query, field_ids)
        yield SSE.patch_elements(html)
        yield SSE.patch_signals({"isSearching": False})


@require_GET
def version_view(_request: HttpRequest) -> JsonResponse:
    """Report the running build so a deploy can be verified from outside.

    Deliberately unauthenticated and free of database or cache access: CI polls
    this after deploying to confirm the new image is actually serving traffic.
    A deploy that silently never happened is otherwise invisible.

    Returns:
        The application version and the git SHA baked in at image build time.
    """
    return JsonResponse({"version": settings.APP_VERSION, "commit": settings.GIT_COMMIT_SHA})
