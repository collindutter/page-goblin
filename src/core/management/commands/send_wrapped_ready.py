"""One-time push: tell members their club's Wrapped is ready.

Dry run by default: it prints who would get what and sends nothing. Pass ``--send`` to send.
Each member gets at most one push per club per year (recorded in SentReminderRecord), so
running it again only reaches members who weren't reached before, like someone who turned
on notifications since.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q
from webpush.models import PushInformation

from core.models import BookClub, User
from core.notifications.models import SentReminderRecord
from core.notifications.sender import NotificationLogContext, send_notification
from core.services.wrapped import can_open_wrapped, default_wrapped_year, is_wrapped_season, wrapped_closes_on

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from datetime import date

NOTIFICATION_TYPE = "wrapped_ready"


def record_type(year: int) -> str:
    """The SentReminderRecord type for one year's push, so next year's can go out too."""
    return f"{NOTIFICATION_TYPE}_{year}"


@dataclass(frozen=True)
class WrappedReadyPush:
    """One club's "Wrapped is ready" push."""

    club: BookClub
    year: int
    title: str
    body: str
    url: str


def wrapped_ready_push(club: BookClub, year: int, closes_on: date) -> WrappedReadyPush:
    """The push for one club."""
    return WrappedReadyPush(
        club=club,
        year=year,
        title=f"Your {year} Wrapped is ready - {club.name}",
        body=(
            "See your club's year in books, from the favorite pick to the toughest critic. "
            f"Open until {closes_on:%b} {closes_on.day}."
        ),
        url=f"/book-clubs/{club.id}/wrapped/{year}/",
    )


class Command(BaseCommand):
    """Send each member one push per club whose Wrapped is ready."""

    help = (
        "Tell members their club's Wrapped is ready, one push per club. Dry run unless --send. "
        "Never sends the same club's push to the same member twice."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command line arguments."""
        parser.add_argument("--send", action="store_true", help="Actually send (default is a dry run)")
        parser.add_argument("--only-user", help="Only this username, to try it on yourself first")
        parser.add_argument("--club", help="Only this club's id")

    def handle(self, *_args: object, **options: object) -> None:
        """Execute the command."""
        send = bool(options["send"])
        if not is_wrapped_season():
            msg = "Wrapped isn't open right now, so there's nothing to announce."
            raise CommandError(msg)
        year = default_wrapped_year()
        closes_on = wrapped_closes_on(year)

        # Demo sessions make throwaway clubs; their members never get pushes.
        real_members = Count("members", filter=Q(members__is_demo=False, members__is_active=True))
        clubs = BookClub.objects.annotate(member_count=real_members).filter(member_count__gt=0).order_by("name")
        if options["club"]:
            clubs = clubs.filter(id=options["club"])
        clubs = [club for club in clubs if club.has_wrapped(year)]

        users_with_push = set(PushInformation.objects.values_list("user_id", flat=True).distinct())
        only_user = options["only_user"]
        if only_user and not User.objects.filter(username=only_user).exists():
            msg = f"No user named {only_user}."
            raise CommandError(msg)

        tally: Counter = Counter()
        self.stdout.write(f"{'Sending' if send else 'Dry run'}: {year} Wrapped, {len(clubs)} club(s) with a recap.")
        for club in clubs:
            push = wrapped_ready_push(club, year, closes_on)
            members = club.members.filter(is_demo=False, is_active=True).order_by("username")
            if only_user:
                members = members.filter(username=only_user)
            club_tally: Counter = Counter()
            for member in members:
                outcome = self._notify(member, push, users_with_push=users_with_push, send=send)
                club_tally[outcome] += 1
            tally.update(club_tally)
            self.stdout.write(f"\n{club.name}  {push.url}")
            self.stdout.write(f"  Title: {push.title}")
            self.stdout.write(f"  Body:  {push.body}")
            self.stdout.write("  " + ", ".join(f"{key}: {count}" for key, count in sorted(club_tally.items())))

        self.stdout.write("")
        self.stdout.write(
            "Total  " + (", ".join(f"{key}: {count}" for key, count in sorted(tally.items())) or "nobody")
        )
        if not send:
            self.stdout.write(self.style.WARNING("Nothing was sent. Run again with --send to send."))

    def _notify(self, member: User, push: WrappedReadyPush, *, users_with_push: set, send: bool) -> str:
        """Send (or count) one member's push for one club, and say what happened."""
        if not can_open_wrapped(member, push.year):
            return "can't open Wrapped"
        if SentReminderRecord.objects.has_been_sent(push.club, record_type(push.year), member):
            return "already sent"
        if member.id not in users_with_push:
            return "no notifications on"
        if not send:
            return "would send"
        log_context = NotificationLogContext(
            notification_type=NOTIFICATION_TYPE,
            book_club_id=str(push.club.id),
            book_club_name=push.club.name,
            source="wrapped_ready",
        )
        if send_notification(member, push.title, push.body, push.url, log_context=log_context):
            SentReminderRecord.objects.record_sent(push.club, record_type(push.year), member)
            return "sent"
        return "send failed"
