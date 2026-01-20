"""Management command to backfill suggested_by_user for historical book entries."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import BookClub, BookClubCurrentBookHistory, User

if TYPE_CHECKING:
    from argparse import ArgumentParser

# Minimum rows: headers, books, recommenders
MIN_CSV_ROWS = 3


class Command(BaseCommand):
    """Backfill suggested_by_user field for historical book entries."""

    help = "Backfill suggested_by_user for books imported without poll data"

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command line arguments."""
        parser.add_argument(
            "--book-club",
            required=True,
            help="Book club UUID",
        )
        parser.add_argument(
            "--csv-file",
            required=True,
            help="Path to the CSV file with book/recommender data",
        )
        parser.add_argument(
            "--user-mapping",
            required=True,
            nargs="+",
            help="Mapping of CSV names to usernames (format: CSVName=username)",
        )
        parser.add_argument(
            "--start-column",
            type=int,
            default=4,
            help="Column index (0-based) where book data starts (default: 4)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate without making changes",
        )

    def handle(self, *args, **options) -> None:  # noqa: ANN002, ANN003, ARG002
        """Execute the command."""
        csv_path = Path(options["csv_file"])
        if not csv_path.exists():
            msg = f"CSV file not found: {csv_path}"
            raise CommandError(msg)

        book_club = self._get_book_club(options["book_club"])
        self.stdout.write(f"Found book club: {book_club.name}")

        user_mapping = self._parse_user_mapping(options["user_mapping"])
        self.stdout.write(f"User mapping: {user_mapping}")

        csv_data = self._parse_csv(csv_path, options["start_column"])
        self.stdout.write(f"Found {len(csv_data)} books with recommenders in CSV")

        history_entries = list(
            BookClubCurrentBookHistory.objects.filter(
                book_club=book_club,
                set_from_poll__isnull=True,
            )
            .select_related("book")
            .order_by("set_at")
        )
        self.stdout.write(f"Found {len(history_entries)} history entries without polls")

        if len(history_entries) != len(csv_data):
            self.stdout.write(
                self.style.WARNING(
                    f"Warning: CSV has {len(csv_data)} books but found {len(history_entries)} history entries"
                )
            )

        updates = self._match_entries(csv_data, history_entries, user_mapping)

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\n[DRY RUN] Would update:"))
            for entry, user in updates:
                self.stdout.write(f"  {entry.book.title} -> suggested by {user.username}")
            return

        with transaction.atomic():
            for entry, user in updates:
                entry.suggested_by_user = user
                entry.save(update_fields=["suggested_by_user"])
                self.stdout.write(f"Updated: {entry.book.title} -> suggested by {user.username}")

        self.stdout.write(self.style.SUCCESS(f"\nUpdated {len(updates)} entries!"))

    def _get_book_club(self, identifier: str) -> BookClub:
        """Get book club by UUID."""
        try:
            return BookClub.objects.get(id=identifier)
        except (BookClub.DoesNotExist, ValueError) as e:
            msg = f"Book club not found: {identifier}"
            raise CommandError(msg) from e

    def _parse_user_mapping(self, mappings: list[str]) -> dict[str, User]:
        """Parse user mapping arguments into dict of CSV name -> User."""
        result = {}
        for mapping in mappings:
            if "=" not in mapping:
                msg = f"Invalid mapping format: {mapping}. Expected 'CSVName=username'"
                raise CommandError(msg)
            csv_name, username = mapping.split("=", 1)
            try:
                result[csv_name] = User.objects.get(username=username)
            except User.DoesNotExist:
                msg = f"User not found: {username}"
                raise CommandError(msg)  # noqa: B904
        return result

    def _parse_csv(self, csv_path: Path, start_column: int) -> list[tuple[str, str]]:
        """Parse CSV to extract (book_key, recommender) pairs."""
        with csv_path.open(encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            rows = list(reader)

        if len(rows) < MIN_CSV_ROWS:
            msg = "CSV must have at least 3 rows (headers, books, recommenders)"
            raise CommandError(msg)

        books = rows[1][start_column:]
        recommenders = rows[2][start_column:]

        # Pair books with recommenders, stopping at empty values
        result = []
        for book, recommender in zip(books, recommenders, strict=False):
            if not book.strip():
                break
            result.append((book.strip(), recommender.strip()))

        return result

    def _match_entries(
        self,
        csv_data: list[tuple[str, str]],
        history_entries: list[BookClubCurrentBookHistory],
        user_mapping: dict[str, User],
    ) -> list[tuple[BookClubCurrentBookHistory, User]]:
        """Match CSV data with history entries by order."""
        updates = []
        for i, (book_key, recommender) in enumerate(csv_data):
            if i >= len(history_entries):
                self.stdout.write(self.style.WARNING(f"No history entry for book #{i + 1}: {book_key}"))
                continue

            entry = history_entries[i]
            user = user_mapping.get(recommender)

            if not user:
                self.stdout.write(self.style.WARNING(f"No user mapping for recommender: {recommender}"))
                continue

            self.stdout.write(f"Matched: {book_key} ({entry.book.title}) -> {recommender} ({user.username})")
            updates.append((entry, user))

        return updates
