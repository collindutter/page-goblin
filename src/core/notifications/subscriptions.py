"""Saving and removing a member's push sign-ups, one row per device.

django-webpush's own save matches a sign-up on every field, user agent included. The
notification settings page re-sends the browser's sign-up on each visit, so once the user
agent changes (an iOS update, say) the same device gets saved again and every push arrives
twice. Here a device is identified by its push endpoint alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction
from webpush.models import PushInformation, SubscriptionInfo

if TYPE_CHECKING:
    from core.models import User


@transaction.atomic
def save_push_subscription(  # noqa: PLR0913
    user: User,
    *,
    endpoint: str,
    auth: str,
    p256dh: str,
    browser: str,
    user_agent: str = "",
) -> SubscriptionInfo:
    """Sign this device up for the user's pushes, reusing the row it already has.

    A device belongs to one member: if someone else signed it up before, it moves to this
    user, the newest one to save it.
    """
    existing = list(SubscriptionInfo.objects.select_for_update().filter(endpoint=endpoint).order_by("-id"))
    if existing:
        subscription, extras = existing[0], existing[1:]
        if extras:
            SubscriptionInfo.objects.filter(id__in=[extra.id for extra in extras]).delete()
        subscription.auth = auth
        subscription.p256dh = p256dh
        subscription.browser = browser
        subscription.user_agent = user_agent[:500]
        subscription.save()
    else:
        subscription = SubscriptionInfo.objects.create(
            endpoint=endpoint, auth=auth, p256dh=p256dh, browser=browser, user_agent=user_agent[:500]
        )

    # Another member signed this device up before: it's this user's now.
    PushInformation.objects.filter(subscription=subscription, user__isnull=False).exclude(user=user).delete()

    rows = list(PushInformation.objects.filter(subscription=subscription, user=user, group__isnull=True).order_by("id"))
    if not rows:
        PushInformation.objects.create(subscription=subscription, user=user)
    elif len(rows) > 1:
        PushInformation.objects.filter(id__in=[row.id for row in rows[1:]]).delete()
    return subscription


@transaction.atomic
def remove_push_subscription(user: User, *, endpoint: str) -> None:
    """Stop the user's pushes to this device and forget the device if nobody else uses it."""
    PushInformation.objects.filter(user=user, subscription__endpoint=endpoint).delete()
    SubscriptionInfo.objects.filter(endpoint=endpoint, webpush_info__isnull=True).delete()


def push_subscriptions_for(user: User) -> list[SubscriptionInfo]:
    """The user's devices, one per push endpoint, newest sign-up first."""
    subscriptions = SubscriptionInfo.objects.filter(webpush_info__user=user).order_by("-id")
    seen: set[str] = set()
    unique: list[SubscriptionInfo] = []
    for subscription in subscriptions:
        if subscription.endpoint in seen:
            continue
        seen.add(subscription.endpoint)
        unique.append(subscription)
    return unique
