# Generated migration for allowing independent book reading tracking

from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_book_and_book_club(apps, schema_editor):
    """Backfill book_club and book fields from existing meeting relationships."""
    BookClubRating = apps.get_model("core", "BookClubRating")

    for rating in BookClubRating.objects.select_related("meeting__book_club", "meeting__book"):
        rating.book_club = rating.meeting.book_club
        rating.book = rating.meeting.book
        rating.save(update_fields=["book_club", "book"])


class Migration(migrations.Migration):
    """Migration to allow marking books as read independently of meetings."""

    dependencies = [
        ("core", "0024_alter_bookclubpoll_title"),
    ]

    operations = [
        # Step 1: Add book_club field (nullable initially)
        migrations.AddField(
            model_name="bookclubrating",
            name="book_club",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="ratings",
                to="core.bookclub",
            ),
        ),
        # Step 2: Add book field (nullable initially)
        migrations.AddField(
            model_name="bookclubrating",
            name="book",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="book_club_ratings",
                to="core.book",
            ),
        ),
        # Step 3: Backfill book_club and book from existing meeting relationships
        migrations.RunPython(backfill_book_and_book_club, migrations.RunPython.noop),
        # Step 4: Make book_club and book non-nullable
        migrations.AlterField(
            model_name="bookclubrating",
            name="book_club",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="ratings",
                to="core.bookclub",
            ),
        ),
        migrations.AlterField(
            model_name="bookclubrating",
            name="book",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="book_club_ratings",
                to="core.book",
            ),
        ),
        # Step 5: Make meeting nullable and change to SET_NULL on delete
        migrations.AlterField(
            model_name="bookclubrating",
            name="meeting",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="ratings",
                to="core.meeting",
            ),
        ),
        # Step 6: Remove old unique constraint
        migrations.AlterUniqueTogether(
            name="bookclubrating",
            unique_together=set(),
        ),
        # Step 7: Add new unique constraint
        migrations.AlterUniqueTogether(
            name="bookclubrating",
            unique_together={("book_club", "book", "rated_by_user")},
        ),
    ]
