"""Management command to backfill Open Library metadata for existing books."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import httpx
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from core.models import Book, BookClubCurrentBookHistory, BookClubMembership, BookClubPollOption

if TYPE_CHECKING:
    from argparse import ArgumentParser


# Open Library API configuration
OPEN_LIBRARY_SEARCH_URL = "https://openlibrary.org/search.json"
OPEN_LIBRARY_FIELDS = "key,title,author_name,first_publish_year,cover_i,number_of_pages_median"
OPEN_LIBRARY_TIMEOUT = 10.0
REQUEST_DELAY = 1.0  # seconds between requests to be polite to the API


class Command(BaseCommand):
    """Backfill Open Library metadata for books missing it."""

    help = "Backfill Open Library metadata (cover, page count, year) for books"

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command line arguments."""
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be updated without making changes",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Limit number of books to process (0 = no limit)",
        )
        parser.add_argument(
            "--include-orphans",
            action="store_true",
            help="Include books not referenced by any active book club (excluded by default)",
        )
        parser.add_argument(
            "--book-id",
            help="Process a specific book by UUID",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Re-fetch metadata even for books that already have open_library_key",
        )

    def handle(self, *args, **options) -> None:  # noqa: ANN002, ANN003, ARG002, C901
        """Execute the command."""
        books = self._get_books_to_process(options)

        if not books:
            self.stdout.write(self.style.WARNING("No books found to process"))
            return

        self.stdout.write(f"Found {len(books)} books to process")

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\n[DRY RUN MODE - No changes will be made]\n"))

        updated = 0
        skipped = 0
        not_found = 0
        errors = 0

        for i, book in enumerate(books, 1):
            self.stdout.write(f"\n[{i}/{len(books)}] Processing: {book.title} by {book.author or 'Unknown'}")

            try:
                action, result = self._search_and_confirm(book, dry_run=options["dry_run"])

                if action == "not_found":
                    not_found += 1
                elif action == "skip":
                    skipped += 1
                elif action == "apply" and result:
                    if not options["dry_run"]:
                        self._update_book(book, result)
                    updated += 1

            except httpx.HTTPError as e:
                self.stdout.write(self.style.ERROR(f"  HTTP error: {e}"))
                errors += 1

            except Exception as e:  # noqa: BLE001
                self.stdout.write(self.style.ERROR(f"  Unexpected error: {e}"))
                errors += 1

            # Rate limiting - be polite to Open Library
            if i < len(books):
                time.sleep(REQUEST_DELAY)

        self.stdout.write("\n" + "=" * 50)
        self.stdout.write(f"Updated: {updated}")
        self.stdout.write(f"Skipped: {skipped}")
        self.stdout.write(f"Not found: {not_found}")
        self.stdout.write(f"Errors: {errors}")

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\n[DRY RUN] No changes were made"))
        else:
            self.stdout.write(self.style.SUCCESS(f"\nSuccessfully updated {updated} books!"))

    def _search_and_confirm(self, book: Book, *, dry_run: bool) -> tuple[str, dict[str, Any] | None]:
        """Search for a book and prompt for confirmation.

        Returns:
            Tuple of (action, result) where action is:
            - "apply": Use the result for updating
            - "skip": User skipped this book
            - "not_found": No match found
        """
        search_query = f"{book.title} {book.author or ''}".strip()

        while True:
            result = self._search_open_library(book.title, book.author, query_override=search_query)

            if not result:
                self.stdout.write(self.style.WARNING("  No match found on Open Library"))
                # Prompt for retry with new search term
                new_query = input("  Enter new search term (or press Enter to skip): ").strip()
                if not new_query:
                    return ("not_found", None)
                search_query = new_query
                time.sleep(REQUEST_DELAY)
                continue

            self._display_match(result)

            # Prompt for confirmation (even in dry run for testing)
            action_text = "Would apply" if dry_run else "Apply"
            response = input(f"  {action_text} this match? [y]es / [n]o / [r]etry with new search: ").strip().lower()

            if response in ("y", "yes", ""):
                return ("apply", result)
            if response in ("n", "no"):
                self.stdout.write(self.style.WARNING("  Skipped"))
                return ("skip", None)
            if response in ("r", "retry"):
                new_query = input("  Enter new search term: ").strip()
                if new_query:
                    search_query = new_query
                    time.sleep(REQUEST_DELAY)
                    continue
            # Invalid input, ask again
            self.stdout.write("  Invalid input. Please enter y, n, or r.")

    def _get_books_to_process(self, options: dict[str, Any]) -> list[Book]:
        """Get the list of books to process based on options."""
        if options["book_id"]:
            try:
                return [Book.objects.get(id=options["book_id"])]
            except Book.DoesNotExist:
                self.stdout.write(self.style.ERROR(f"Book not found: {options['book_id']}"))
                return []

        queryset = Book.objects.all()

        # Only process books without Open Library data (unless --force)
        if not options["force"]:
            queryset = queryset.filter(Q(open_library_key="") | Q(open_library_key__isnull=True))

        # Only include books from active book clubs (those with at least one member)
        if not options["include_orphans"]:
            # Get book clubs that have at least one member
            active_club_ids = BookClubMembership.objects.values_list("book_club_id", flat=True).distinct()

            # Get books referenced by active book clubs via history or polls
            book_ids_from_history = BookClubCurrentBookHistory.objects.filter(
                book_club_id__in=active_club_ids
            ).values_list("book_id", flat=True)

            book_ids_from_polls = BookClubPollOption.objects.filter(poll__book_club_id__in=active_club_ids).values_list(
                "book_id", flat=True
            )

            active_book_ids = set(book_ids_from_history) | set(book_ids_from_polls)
            queryset = queryset.filter(id__in=active_book_ids)

        queryset = queryset.order_by("title")

        if options["limit"] > 0:
            queryset = queryset[: options["limit"]]

        return list(queryset)

    def _search_open_library(
        self, title: str, author: str, *, query_override: str | None = None
    ) -> dict[str, Any] | None:
        """Search Open Library for a book by title and author."""
        # Use override if provided, otherwise build from title/author
        if query_override:
            query = query_override
        else:
            query_parts = [title]
            if author:
                query_parts.append(author)
            query = " ".join(query_parts)

        with httpx.Client(timeout=OPEN_LIBRARY_TIMEOUT) as client:
            response = client.get(
                OPEN_LIBRARY_SEARCH_URL,
                params={
                    "q": query,
                    "fields": OPEN_LIBRARY_FIELDS,
                    "limit": 1,  # Just get the top result
                },
                headers={
                    "User-Agent": "PageGoblin/1.0 (Book Club App; https://github.com/ethanharlig/page-goblin)",
                },
            )
            response.raise_for_status()
            data = response.json()

        docs = data.get("docs", [])
        if not docs:
            return None

        doc = docs[0]
        authors = doc.get("author_name", [])

        return {
            "title": doc.get("title", ""),
            "author": authors[0] if authors else "",
            "first_publish_year": doc.get("first_publish_year"),
            "cover_id": doc.get("cover_i"),
            "page_count": doc.get("number_of_pages_median"),
            "open_library_key": doc.get("key", ""),
        }

    def _display_match(self, result: dict[str, Any]) -> None:
        """Display the match information."""
        self.stdout.write(self.style.SUCCESS(f"  Found: {result['title']} by {result['author']}"))
        if result["cover_id"]:
            self.stdout.write(f"    cover_id: {result['cover_id']}")
        if result["page_count"]:
            self.stdout.write(f"    page_count: {result['page_count']}")
        if result["first_publish_year"]:
            self.stdout.write(f"    first_publish_year: {result['first_publish_year']}")
        if result["open_library_key"]:
            self.stdout.write(f"    open_library_key: {result['open_library_key']}")

    def _update_book(self, book: Book, result: dict[str, Any]) -> None:
        """Update a book with Open Library metadata."""
        with transaction.atomic():
            book.open_library_key = result["open_library_key"] or ""
            book.cover_id = result["cover_id"]
            book.page_count = result["page_count"]
            book.first_publish_year = result["first_publish_year"]

            # Also update URL if book doesn't have one and we have an Open Library key
            if not book.url and result["open_library_key"]:
                book.url = f"https://openlibrary.org{result['open_library_key']}"

            book.save(
                update_fields=[
                    "open_library_key",
                    "cover_id",
                    "page_count",
                    "first_publish_year",
                    "url",
                ]
            )
