"""Management command to import historical book club data from CSV."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import (
    Book,
    BookClub,
    BookClubCurrentBookHistory,
    BookClubRating,
    User,
)

if TYPE_CHECKING:
    from argparse import ArgumentParser


# Month name to number mapping
MONTH_MAP = {
    "jan": 1,
    "feb": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

# Values that indicate "didn't read"
SKIP_VALUES = {"x", "-", "will read", "forcibly removed", ""}

# Constants
MONTH_YEAR_PARTS = 2
MIN_CSV_ROWS = 4
RATING_MIN = 0.0
RATING_MAX = 10.0
MONTHS_IN_YEAR = 12


def parse_month_year(header: str) -> tuple[int, int] | None:
    """Parse a month/year header like 'April 2025' into (month, year).

    Args:
        header: The header string to parse.

    Returns:
        Tuple of (month, year) or None if not parseable.
    """
    parts = header.strip().lower().split()
    if len(parts) != MONTH_YEAR_PARTS:
        return None

    month_str, year_str = parts
    month = MONTH_MAP.get(month_str)
    if month is None:
        return None

    try:
        year = int(year_str)
    except ValueError:
        return None

    return (month, year)


class Command(BaseCommand):
    """Import historical book club data from a CSV file."""

    help = "Import historical book club data (books, reading history, ratings) from CSV"

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command line arguments."""
        parser.add_argument(
            "--book-club",
            required=True,
            help="Book club shortcode or UUID",
        )
        parser.add_argument(
            "--csv-file",
            required=True,
            help="Path to the CSV file with ratings data",
        )
        parser.add_argument(
            "--config-file",
            required=True,
            help="Path to JSON config file with book metadata and user mapping",
        )
        parser.add_argument(
            "--admin-user",
            required=True,
            help="Username of admin to credit for book changes",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate without making changes",
        )
        parser.add_argument(
            "--start-column",
            type=int,
            default=4,
            help="Column index (0-based) where book data starts (default: 4 for April)",
        )
        parser.add_argument(
            "--close-last",
            action="store_true",
            help="Close the last book's history entry (set closed_at to 1st of next month)",
        )

    def handle(self, *args, **options) -> None:  # noqa: ANN002, ANN003, ARG002
        """Execute the command."""
        csv_path = Path(options["csv_file"])
        config_path = Path(options["config_file"])

        self._validate_files_exist(csv_path, config_path)

        config = self._load_config(config_path)
        books_config = config.get("books", {})
        users_config = config.get("users", {})

        book_club = self._get_book_club(options["book_club"])
        self.stdout.write(f"Found book club: {book_club.name}")

        admin_user = self._get_admin_user(options["admin_user"])
        self.stdout.write(f"Admin user: {admin_user.username}")

        csv_data = self._parse_csv(csv_path, options["start_column"])

        self._validate_config(csv_data, books_config, users_config)
        self._display_summary(csv_data, books_config, users_config, book_club)

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\n[DRY RUN] No changes made."))
            return

        with transaction.atomic():
            self._import_data(
                csv_data, books_config, users_config, book_club, admin_user, close_last=options["close_last"]
            )

        self.stdout.write(self.style.SUCCESS("\nImport completed successfully!"))

    def _validate_files_exist(self, csv_path: Path, config_path: Path) -> None:
        """Validate that required files exist."""
        if not csv_path.exists():
            msg = f"CSV file not found: {csv_path}"
            raise CommandError(msg)
        if not config_path.exists():
            msg = f"Config file not found: {config_path}"
            raise CommandError(msg)

    def _load_config(self, config_path: Path) -> dict:
        """Load and return the JSON config file."""
        with config_path.open() as f:
            return json.load(f)

    def _get_book_club(self, identifier: str) -> BookClub:
        """Get book club by shortcode or UUID."""
        try:
            return BookClub.objects.get(shortcode=identifier)
        except BookClub.DoesNotExist:
            pass

        try:
            return BookClub.objects.get(id=identifier)
        except BookClub.DoesNotExist, ValueError, Exception:  # noqa: BLE001
            msg = f"Book club not found: {identifier}"
            raise CommandError(msg)  # noqa: B904

    def _get_admin_user(self, username: str) -> User:
        """Get admin user by username."""
        try:
            return User.objects.get(username=username)
        except User.DoesNotExist:
            msg = f"Admin user not found: {username}"
            raise CommandError(msg)  # noqa: B904

    def _validate_config(self, csv_data: dict, books_config: dict, users_config: dict) -> None:
        """Validate that all required config entries exist."""
        missing_books = [b for b in csv_data["books"] if b not in books_config]
        if missing_books:
            msg = f"Missing book metadata in config for: {', '.join(missing_books)}"
            raise CommandError(msg)

        # Warn about missing users but don't error - they'll be skipped
        missing_users = [u for u in csv_data["ratings"] if u not in users_config]
        if missing_users:
            self.stdout.write(self.style.WARNING(f"Skipping unmapped CSV users: {', '.join(missing_users)}"))

        invalid_usernames = [
            f"{csv_name} -> {username}"
            for csv_name, username in users_config.items()
            if csv_name in csv_data["ratings"] and not User.objects.filter(username=username).exists()
        ]
        if invalid_usernames:
            msg = f"Users not found in database: {', '.join(invalid_usernames)}"
            raise CommandError(msg)

    def _parse_csv(self, csv_path: Path, start_column: int) -> dict:
        """Parse the CSV file and extract book/rating data.

        Args:
            csv_path: Path to CSV file.
            start_column: Column index where book data starts.

        Returns:
            Dict with 'headers', 'books', 'recommenders', 'ratings' keys.
        """
        with csv_path.open(encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            rows = list(reader)

        if len(rows) < MIN_CSV_ROWS:
            msg = "CSV must have at least 4 rows (headers, books, recommenders, ratings)"
            raise CommandError(msg)

        headers = rows[0][start_column:]
        books = rows[1][start_column:]
        recommenders = rows[2][start_column:]

        parsed_headers = []
        for header in headers:
            parsed = parse_month_year(header)
            if parsed:
                parsed_headers.append(parsed)
            else:
                break

        books = books[: len(parsed_headers)]
        recommenders = recommenders[: len(parsed_headers)]

        ratings = {}
        for row in rows[3:]:
            if not row or not row[0].strip():
                continue

            member_name = row[0].strip()
            member_ratings = row[start_column : start_column + len(parsed_headers)]

            while len(member_ratings) < len(parsed_headers):
                member_ratings.append("")

            ratings[member_name] = member_ratings

        return {
            "headers": parsed_headers,
            "books": books,
            "recommenders": recommenders,
            "ratings": ratings,
        }

    def _display_summary(
        self,
        csv_data: dict,
        books_config: dict,
        users_config: dict,
        book_club: BookClub,
    ) -> None:
        """Display import summary."""
        self.stdout.write("\n" + "=" * 60)
        self.stdout.write("IMPORT SUMMARY")
        self.stdout.write("=" * 60)

        self.stdout.write(f"\nBook Club: {book_club.name}")
        self.stdout.write(f"Books to import: {len(csv_data['books'])}")
        self.stdout.write(f"Members with ratings: {len(csv_data['ratings'])}")

        self.stdout.write("\nBooks:")
        for i, (book_key, (month, year)) in enumerate(zip(csv_data["books"], csv_data["headers"], strict=False)):
            book_meta = books_config.get(book_key, {})
            title = book_meta.get("title", book_key)
            author = book_meta.get("author", "Unknown")
            self.stdout.write(f"  {i + 1}. {title} by {author} ({month}/{year})")

        self.stdout.write("\nUser Mapping:")
        for csv_name in csv_data["ratings"]:
            username = users_config.get(csv_name)
            if username:
                self.stdout.write(f"  {csv_name} -> {username}")
            else:
                self.stdout.write(self.style.WARNING(f"  {csv_name} -> [SKIPPED]"))

        self.stdout.write("\nRatings per book:")
        for i, book_key in enumerate(csv_data["books"]):
            count = sum(
                1
                for member_ratings in csv_data["ratings"].values()
                if i < len(member_ratings) and member_ratings[i].strip().lower() not in SKIP_VALUES
            )
            self.stdout.write(f"  {book_key}: {count} ratings")

    def _import_data(  # noqa: PLR0913
        self,
        csv_data: dict,
        books_config: dict,
        users_config: dict,
        book_club: BookClub,
        admin_user: User,
        *,
        close_last: bool,
    ) -> None:
        """Import the data into the database."""
        club_members = {m.user.username: m.user for m in book_club.memberships.select_related("user")}

        csv_to_user = {
            csv_name: User.objects.get(username=username)
            for csv_name, username in users_config.items()
            if csv_name in csv_data["ratings"]
        }

        previous_history = None
        last_month = None
        last_year = None

        for i, (book_key, (month, year)) in enumerate(zip(csv_data["books"], csv_data["headers"], strict=False)):
            book_meta = books_config[book_key]

            book = Book.objects.create(
                title=book_meta["title"],
                author=book_meta["author"],
                url=book_meta.get("url", ""),
            )
            self.stdout.write(f"Created book: {book.title}")

            if previous_history:
                set_at = datetime(year, month, 1, tzinfo=UTC)
                previous_history.closed_at = set_at
                previous_history.save(update_fields=["closed_at"])

            set_at = datetime(year, month, 1, tzinfo=UTC)
            history = BookClubCurrentBookHistory.objects.create(
                book_club=book_club,
                book=book,
                set_by_user=admin_user,
                set_from_poll=None,
            )
            BookClubCurrentBookHistory.objects.filter(pk=history.pk).update(set_at=set_at)
            self.stdout.write(f"  Created history entry for {month}/{year}")

            previous_history = history
            last_month = month
            last_year = year

            ratings_created, didnt_read_created = self._create_ratings_for_book(
                csv_data, csv_to_user, club_members, users_config, book_club, book=book, book_index=i
            )

            self.stdout.write(f"  Created {ratings_created} ratings, {didnt_read_created} 'didn't read' entries")

        # Close the last history entry if requested
        if close_last and previous_history and last_month and last_year:
            # Calculate next month
            next_month = last_month + 1
            next_year = last_year
            if next_month > MONTHS_IN_YEAR:
                next_month = 1
                next_year += 1
            closed_at = datetime(next_year, next_month, 1, tzinfo=UTC)
            previous_history.closed_at = closed_at
            previous_history.save(update_fields=["closed_at"])
            self.stdout.write(f"  Closed last history entry at {next_month}/{next_year}")

        self.stdout.write(f"\nTotal books imported: {len(csv_data['books'])}")

    def _create_ratings_for_book(  # noqa: PLR0913
        self,
        csv_data: dict,
        csv_to_user: dict,
        club_members: dict,
        users_config: dict,
        book_club: BookClub,
        *,
        book: Book,
        book_index: int,
    ) -> tuple[int, int]:
        """Create ratings for a single book.

        Returns:
            Tuple of (ratings_created, didnt_read_created).
        """
        ratings_created = 0
        didnt_read_created = 0
        users_with_ratings: set[str] = set()

        for csv_name, member_ratings in csv_data["ratings"].items():
            user = csv_to_user.get(csv_name)
            if not user:
                continue

            users_with_ratings.add(user.username)
            rating_str = member_ratings[book_index].strip().lower() if book_index < len(member_ratings) else ""

            if rating_str in SKIP_VALUES:
                self._create_didnt_read_rating(book_club, book, user)
                didnt_read_created += 1
            else:
                created = self._create_numeric_rating(book_club, book, user, rating_str, csv_name)
                if created:
                    ratings_created += 1
                else:
                    didnt_read_created += 1

        mapped_usernames = {users_config.get(name) for name in csv_data["ratings"]}
        for username, user in club_members.items():
            if username not in users_with_ratings and username not in mapped_usernames:
                self._create_didnt_read_rating(book_club, book, user)
                didnt_read_created += 1

        return ratings_created, didnt_read_created

    def _create_didnt_read_rating(self, book_club: BookClub, book: Book, user: User) -> None:
        """Create a 'didn't read' rating entry."""
        BookClubRating.objects.create(
            book_club=book_club,
            book=book,
            rated_by_user=user,
            rating=None,
            rating_scale=BookClubRating.RatingScale.TEN_POINT,
        )

    def _create_numeric_rating(
        self,
        book_club: BookClub,
        book: Book,
        user: User,
        rating_str: str,
        csv_name: str,
    ) -> bool:
        """Create a numeric rating entry.

        Returns:
            True if rating was created successfully, False if treated as didn't read.
        """
        try:
            rating_value = float(rating_str)
        except ValueError:
            self.stdout.write(
                self.style.WARNING(f"    Invalid rating '{rating_str}' for {csv_name}, treating as didn't read")
            )
            self._create_didnt_read_rating(book_club, book, user)
            return False

        rating_value = max(RATING_MIN, min(RATING_MAX, rating_value))
        rating_value = round(rating_value, 1)

        BookClubRating.objects.create(
            book_club=book_club,
            book=book,
            rated_by_user=user,
            rating=rating_value,
            rating_scale=BookClubRating.RatingScale.TEN_POINT,
        )
        return True
