"""Management command to award stickers (#488)."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import UserSticker

if TYPE_CHECKING:
    from argparse import ArgumentParser


class Command(BaseCommand):
    """Award stickers for ratings that already exist."""

    help = (
        "Copy created_at into rated_at for ratings from before stickers, then replay every "
        "rating per club in rated_at order through the sticker rules, pinning awarded_at to "
        "each rating's timestamp. Run once at launch so existing "
        "members don't start with an empty shelf. Safe to run again; sends no pushes "
        "and adds no feed entries."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Add command line arguments."""
        parser.add_argument(
            "--backfill",
            action="store_true",
            help="Replay all existing ratings through the sticker rules",
        )

    def handle(self, *_args: object, **options: object) -> None:
        """Execute the command."""
        if not options["backfill"]:
            msg = "Nothing to do. Pass --backfill to award stickers for existing ratings."
            raise CommandError(msg)

        with transaction.atomic():
            awarded = UserSticker.objects.backfill()

        counts = Counter(sticker.definition.name for sticker in awarded)
        for name, count in sorted(counts.items()):
            self.stdout.write(f"  {name}: {count}")
        self.stdout.write(self.style.SUCCESS(f"Awarded {len(awarded)} sticker(s)."))
