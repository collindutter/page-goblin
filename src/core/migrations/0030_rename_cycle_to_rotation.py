"""Rename cycle to rotation throughout the codebase."""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Rename cycle-related models and fields to rotation."""

    dependencies = [
        ("core", "0029_alter_bookclub_club_picture_and_more"),
    ]

    operations = [
        # Step 1: Rename BookClubConfiguration.cycle_enabled to rotation_enabled
        migrations.RenameField(
            model_name="bookclubconfiguration",
            old_name="cycle_enabled",
            new_name="rotation_enabled",
        ),
        # Step 2: Remove the old constraint before renaming
        migrations.RemoveConstraint(
            model_name="bookclubcycle",
            name="unique_active_cycle_per_book_club",
        ),
        # Step 3: Rename BookClubCycle.cycle_number to rotation_number
        migrations.RenameField(
            model_name="bookclubcycle",
            old_name="cycle_number",
            new_name="rotation_number",
        ),
        # Step 4: Rename the BookClubCycle model to BookClubRotation
        migrations.RenameModel(
            old_name="BookClubCycle",
            new_name="BookClubRotation",
        ),
        # Step 5: Add the new constraint with the new name
        migrations.AddConstraint(
            model_name="bookclubrotation",
            constraint=models.UniqueConstraint(
                condition=models.Q(is_active=True),
                fields=("book_club", "is_active"),
                name="unique_active_rotation_per_book_club",
            ),
        ),
        # Step 6: Clear unique_together state FIRST (constraint never existed in PostgreSQL)
        # Must happen before RenameField, or Django tries to drop/recreate the constraint
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterUniqueTogether(
                    name="bookclubcyclemembership",
                    unique_together=set(),
                ),
            ],
        ),
        # Step 7: Rename BookClubCycleMembership.cycle to rotation
        migrations.RenameField(
            model_name="bookclubcyclemembership",
            old_name="cycle",
            new_name="rotation",
        ),
        # Step 8: Rename BookClubCycleMembership.is_in_cycle to is_in_rotation
        migrations.RenameField(
            model_name="bookclubcyclemembership",
            old_name="is_in_cycle",
            new_name="is_in_rotation",
        ),
        # Step 9: Rename the BookClubCycleMembership model to BookClubRotationMembership
        migrations.RenameModel(
            old_name="BookClubCycleMembership",
            new_name="BookClubRotationMembership",
        ),
        # Step 10: Create the unique constraint (it never existed before)
        # Note: Using CREATE UNIQUE INDEX instead of ALTER TABLE ADD CONSTRAINT for SQLite compatibility
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql="CREATE UNIQUE INDEX IF NOT EXISTS core_bookclubrotationmembership_rotation_membership_uniq ON core_bookclubrotationmembership (rotation_id, membership_id);",
                    reverse_sql="DROP INDEX IF EXISTS core_bookclubrotationmembership_rotation_membership_uniq;",
                ),
            ],
            state_operations=[
                migrations.AlterUniqueTogether(
                    name="bookclubrotationmembership",
                    unique_together={("rotation", "membership")},
                ),
            ],
        ),
        # Step 11: Rename BookClubCycleHistory.cycle to rotation
        migrations.RenameField(
            model_name="bookclubcyclehistory",
            old_name="cycle",
            new_name="rotation",
        ),
        # Step 12: Rename the BookClubCycleHistory model to BookClubRotationHistory
        migrations.RenameModel(
            old_name="BookClubCycleHistory",
            new_name="BookClubRotationHistory",
        ),
        # Step 13: Update action_type values from cycle_* to rotation_*
        migrations.RunSQL(
            sql=[
                "UPDATE core_bookclubrotationhistory SET action_type = 'rotation_started' WHERE action_type = 'cycle_started'",
                "UPDATE core_bookclubrotationhistory SET action_type = 'rotation_ended' WHERE action_type = 'cycle_ended'",
                "UPDATE core_bookclubrotationhistory SET action_type = 'rotation_reset' WHERE action_type = 'cycle_reset'",
            ],
            reverse_sql=[
                "UPDATE core_bookclubrotationhistory SET action_type = 'cycle_started' WHERE action_type = 'rotation_started'",
                "UPDATE core_bookclubrotationhistory SET action_type = 'cycle_ended' WHERE action_type = 'rotation_ended'",
                "UPDATE core_bookclubrotationhistory SET action_type = 'cycle_reset' WHERE action_type = 'rotation_reset'",
            ],
        ),
    ]
