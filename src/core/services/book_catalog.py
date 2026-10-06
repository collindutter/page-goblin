"""Shared read-only Open Library lookup used by web search and MCP."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
from django.core.cache import cache

if TYPE_CHECKING:
    from core.reading_commands import TitleSearch


class CatalogUnavailableError(Exception):
    """The external catalog failed; an empty result is not evidence of no matches."""


# Open Library API configuration
OPEN_LIBRARY_SEARCH_URL = "https://openlibrary.org/search.json"
OPEN_LIBRARY_FIELDS = "key,title,author_name,first_publish_year,cover_i,number_of_pages_median"
OPEN_LIBRARY_TIMEOUT = 5.0  # seconds
MAX_SEARCH_RESULTS = 8
MAX_OFFSET = 10000
MIN_QUERY_LENGTH = 2
SEARCH_CACHE_TIMEOUT = 60 * 60  # 1 hour


def _build_cover_url(cover_id: int | None) -> str:
    """Build Open Library cover URL from cover ID."""
    if not cover_id:
        return ""
    return f"https://covers.openlibrary.org/b/id/{cover_id}-S.jpg"


def _build_open_library_url(key: str) -> str:
    """Build Open Library book page URL from work/edition key."""
    if not key:
        return ""
    return f"https://openlibrary.org{key}"


def _transform_search_result(doc: dict[str, Any]) -> dict[str, Any]:
    """Transform an Open Library search result to our format."""
    title = doc.get("title")
    key = doc.get("key")
    authors = doc.get("author_name", [])
    if (
        not isinstance(title, str)
        or not title.strip()
        or not isinstance(key, str)
        or not key.startswith(("/works/", "/books/"))
        or not isinstance(authors, list)
        or any(not isinstance(author, str) for author in authors)
    ):
        msg = "Open Library returned invalid title metadata. Retry later."
        raise CatalogUnavailableError(msg)
    # Get first author if available
    author = authors[0] if authors else ""

    cover_id = doc.get("cover_i")
    open_library_key = doc.get("key", "")

    return {
        "title": doc.get("title", ""),
        "author": author,
        "first_publish_year": doc.get("first_publish_year"),
        "cover_id": cover_id,
        "cover_url": _build_cover_url(cover_id),
        "page_count": doc.get("number_of_pages_median"),
        "open_library_key": open_library_key,
        "url": _build_open_library_url(open_library_key),
    }


async def search_titles(command: TitleSearch) -> dict[str, object]:
    """Resolve title candidates without creating local books or implying club association."""
    return await _search(command.query, command.offset, command.limit, title_only=True)


async def search_books(query: str) -> list[dict[str, Any]]:
    """Preserve the web's general keyword search and result shape."""
    page = await _search(query, 0, MAX_SEARCH_RESULTS, title_only=False)
    return page["results"]


async def _search(query: str, offset: int, limit: int, *, title_only: bool) -> dict[str, Any]:
    cache_key = f"book_catalog:{title_only}:{query.casefold()}:{offset}:{limit}"
    cached = await cache.aget(cache_key)
    if cached is not None:
        return cached
    try:
        async with httpx.AsyncClient(timeout=OPEN_LIBRARY_TIMEOUT) as client:
            response = await client.get(
                OPEN_LIBRARY_SEARCH_URL,
                params={
                    "title" if title_only else "q": query,
                    "fields": OPEN_LIBRARY_FIELDS,
                    "offset": offset,
                    "limit": limit,
                },
                headers={
                    "User-Agent": "PageGoblin/1.0 (Book Club App; https://github.com/ethanharlig/page-goblin)",
                },
            )
            response.raise_for_status()
            data = response.json()
        docs = data["docs"]
        total = data["numFound"]
        if not isinstance(docs, list) or not isinstance(total, int) or isinstance(total, bool) or total < 0:
            msg = "Open Library returned invalid pagination data. Retry later."
            raise CatalogUnavailableError(msg)
        results = [_transform_search_result(doc) for doc in docs[:limit]]
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, IndexError) as error:
        msg = "Open Library is unavailable or returned invalid data. Retry later."
        raise CatalogUnavailableError(msg) from error
    next_offset = offset + limit if results and offset + limit < total and offset + limit <= MAX_OFFSET else None
    page = {
        "source": "Open Library",
        "source_url": OPEN_LIBRARY_SEARCH_URL,
        "query": query,
        "offset": offset,
        "limit": limit,
        "total": total,
        "next_offset": next_offset,
        "results": results,
    }
    await cache.aset(cache_key, page, SEARCH_CACHE_TIMEOUT)
    return page
