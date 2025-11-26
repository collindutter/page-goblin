# Generated manually to make shortcode non-nullable after backfill

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0019_bookclub_shortcode"),
    ]

    operations = [
        migrations.AlterField(
            model_name="bookclub",
            name="shortcode",
            field=models.CharField(
                db_index=True, help_text="Unique 6-character code for joining this book club", max_length=6, unique=True
            ),
        ),
    ]
