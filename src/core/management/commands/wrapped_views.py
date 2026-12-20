"""List who has opened each club's Wrapped, and who hasn't yet (#799).

Read only. Run it on prod to see how Wrapped is landing:

    ./.venv/bin/python src/manage.py wrapped_views
    ./.venv/bin/python src/manage.py wrapped_views --year 2026 --club <club id>

Times are in each club's time zone. Openings from before tracking shipped weren't recorded.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.models import BookClub, WrappedView
from core.services.wrapped import club_time_zone, default_wrapped_year

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from datetime import datetime, tzinfo


def _when(moment: datetime | None, zone: tzinfo) -> str:
    """A short local time like "Dec 20 3:41 PM", or a dash."""
    if moment is None:
        return "-"
    local = timezone.localtime(moment, zone)
    return f"{local:%b} {local.day} {local:%I:%M %p}".replace(" 0", " ")


class Command(BaseCommand):
    """Print, per club, who has opened Wrapped and who hasn't."""

    help = "List who has opened each club's Wrapped and who hasn't yet. Read only."

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command line arguments."""
        parser.add_argument("--year", type=int, help="Which year's Wrapped (default: this season's)")
        parser.add_argument("--club", help="Only this club's id")

    def handle(self, *_args: object, **options: object) -> None:
        """Execute the command."""
        year = int(options["year"]) if options["year"] else default_wrapped_year()  # type: ignore[call-overload]
        views = WrappedView.objects.filter(year=year).select_related("user")
        clubs = BookClub.objects.order_by("name")
        if options["club"]:
            clubs = clubs.filter(id=options["club"])
            if not clubs:
                msg = f"No club with id {options['club']}."
                raise CommandError(msg)
        viewed_club_ids = set(views.values_list("book_club_id", flat=True))
        clubs = [club for club in clubs if club.id in viewed_club_ids or club.has_wrapped(year)]

        self.stdout.write(f"{year} Wrapped: {len(clubs)} club(s). Openings before tracking shipped aren't counted.")
        total_members = total_opened = 0
        for club in clubs:
            opened, members = self._club(club, [view for view in views if view.book_club_id == club.id])
            total_opened += opened
            total_members += members

        self.stdout.write("")
        self.stdout.write(f"Total: {total_opened} of {total_members} member(s) have opened their club's Wrapped.")

    def _club(self, club: BookClub, views: list[WrappedView]) -> tuple[int, int]:
        """Print one club, and return how many members opened it out of how many."""
        zone = club_time_zone(club)
        members = list(club.members.filter(is_demo=False, is_active=True).order_by("username"))
        member_ids = {member.id for member in members}
        by_user = {view.user_id: view for view in views}
        opened = [view for view in views if view.user_id in member_ids]
        opened.sort(key=lambda view: view.first_viewed_at)
        not_yet = [member.username for member in members if member.id not in by_user]
        others = [view for view in views if view.user_id not in member_ids]

        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(f"{club.name}  ({club.id})"))
        self.stdout.write(f"  Opened: {len(opened)} of {len(members)} member(s)")
        if opened:
            self._table(opened, zone)
        self.stdout.write(f"  Not yet: {', '.join(not_yet) if not_yet else 'nobody, everyone has looked'}")
        if others:
            self.stdout.write("  Also opened by people who aren't members now:")
            self._table(others, zone)
        return len(opened), len(members)

    def _table(self, views: list[WrappedView], zone: tzinfo) -> None:
        """Print one row per person: first and last opening, how many times, shares."""
        width = max(len(view.user.username) for view in views)
        self.stdout.write(f"    {'member':<{width}}  {'first opened':<16}  {'last opened':<16}  opens  shares")
        for view in views:
            self.stdout.write(
                f"    {view.user.username:<{width}}  {_when(view.first_viewed_at, zone):<16}  "
                f"{_when(view.last_viewed_at, zone):<16}  {view.view_count:>5}  {view.share_count:>6}"
            )
