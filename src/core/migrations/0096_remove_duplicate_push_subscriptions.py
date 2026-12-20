# Remove push sign-ups saved twice for the same device, so those members stop getting every
# push twice. Keeps one sign-up per device (push endpoint), the newest, and one row per member
# for it. A device shared by two members keeps both members; the save view settles that the
# next time either of them opens notification settings. Undoing this does nothing.

from django.db import migrations
from django.db.models import Count


def remove_duplicate_push_subscriptions(apps, schema_editor):
    SubscriptionInfo = apps.get_model("webpush", "SubscriptionInfo")
    PushInformation = apps.get_model("webpush", "PushInformation")

    repeated = (
        SubscriptionInfo.objects.values("endpoint")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
        .values_list("endpoint", flat=True)
    )
    for endpoint in list(repeated):
        keep, *extras = SubscriptionInfo.objects.filter(endpoint=endpoint).order_by("-id")
        for row in PushInformation.objects.filter(subscription__in=extras):
            if PushInformation.objects.filter(subscription=keep, user_id=row.user_id, group_id=row.group_id).exists():
                row.delete()
            else:
                row.subscription = keep
                row.save(update_fields=["subscription"])
        SubscriptionInfo.objects.filter(id__in=[extra.id for extra in extras]).delete()

    repeated_rows = (
        PushInformation.objects.values("subscription_id", "user_id", "group_id").annotate(n=Count("id")).filter(n__gt=1)
    )
    for key in list(repeated_rows):
        first, *rest = PushInformation.objects.filter(
            subscription_id=key["subscription_id"], user_id=key["user_id"], group_id=key["group_id"]
        ).order_by("id")
        PushInformation.objects.filter(id__in=[row.id for row in rest]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0095_wrappedview"),
        ("webpush", "0007_alter_group_options_alter_pushinformation_options_and_more"),
    ]

    operations = [
        migrations.RunPython(remove_duplicate_push_subscriptions, reverse_code=migrations.RunPython.noop),
    ]
