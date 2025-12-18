"""Add closes_at field to MeetingProposal."""

from datetime import datetime

from django.db import migrations, models
from django.utils import timezone


def populate_closes_at(apps, schema_editor):
    """Set closes_at to date_end + time_end for existing proposals."""
    MeetingProposal = apps.get_model("core", "MeetingProposal")
    for proposal in MeetingProposal.objects.all():
        proposal.closes_at = timezone.make_aware(datetime.combine(proposal.date_end, proposal.time_end))
        proposal.save(update_fields=["closes_at"])


def reverse_populate(apps, schema_editor):
    """Reverse migration - nothing to do."""


class Migration(migrations.Migration):
    """Add closes_at field to MeetingProposal."""

    dependencies = [
        ("core", "0035_alter_book_author"),
    ]

    operations = [
        migrations.AddField(
            model_name="meetingproposal",
            name="closes_at",
            field=models.DateTimeField(
                help_text="When availability responses close",
                null=True,
            ),
        ),
        migrations.RunPython(populate_closes_at, reverse_populate),
        migrations.AlterField(
            model_name="meetingproposal",
            name="closes_at",
            field=models.DateTimeField(
                help_text="When availability responses close",
            ),
        ),
    ]
