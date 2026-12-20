from django.db import migrations


class Migration(migrations.Migration):
    """Join the two 0088 migrations that landed on main at the same time."""

    dependencies = [
        ("core", "0088_managementaction_recommendation_kind"),
        ("core", "0088_rate_place_after_meeting_notification"),
    ]

    operations = []
