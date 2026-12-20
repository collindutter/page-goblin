"""One push sign-up per device, so members don't get every push twice."""

import importlib
import json
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from django.apps import apps
from django.urls import reverse
from webpush.models import PushInformation, SubscriptionInfo

from core.notifications.sender import send_notification

if TYPE_CHECKING:
    from django.http import HttpResponse

ENDPOINT = "https://web.push.apple.com/device-one"
SEND = "core.notifications.sender.send_to_subscription"

cleanup = importlib.import_module("core.migrations.0096_remove_duplicate_push_subscriptions")


def _post(client, status_type="subscribe", endpoint=ENDPOINT, user_agent="iPhone OS 18_1", auth="auth") -> HttpResponse:
    body = {
        "status_type": status_type,
        "subscription": {"endpoint": endpoint, "keys": {"auth": auth, "p256dh": "key"}},
        "browser": "safari",
        "user_agent": user_agent,
        "group": None,
    }
    return client.post(reverse("save_push_subscription"), json.dumps(body), content_type="application/json")


def _sub(endpoint=ENDPOINT, user_agent="old") -> SubscriptionInfo:
    return SubscriptionInfo.objects.create(
        browser="safari", endpoint=endpoint, auth="a", p256dh="p", user_agent=user_agent
    )


@pytest.mark.django_db
class TestSavingASignUp:
    """Opening notification settings again never adds a second row for the same device."""

    def test_saving_twice_keeps_one_row(self, client, user):
        """Opening notification settings twice saves the device once."""
        client.force_login(user)
        assert _post(client).status_code == 201
        assert _post(client).status_code == 201

        assert SubscriptionInfo.objects.count() == 1
        assert PushInformation.objects.filter(user=user).count() == 1

    def test_new_user_agent_reuses_the_row_and_refreshes_it(self, client, user):
        """An iOS update changes the user agent; that used to save the device again."""
        client.force_login(user)
        _post(client, user_agent="iPhone OS 18_1")
        _post(client, user_agent="iPhone OS 18_2", auth="new-auth")

        subscription = SubscriptionInfo.objects.get()
        assert subscription.user_agent == "iPhone OS 18_2"
        assert subscription.auth == "new-auth"
        assert PushInformation.objects.filter(user=user).count() == 1

    def test_existing_duplicates_collapse_on_next_save(self, client, user):
        """A device already saved twice is cleaned up the next time it's saved."""
        for agent in ("a", "b"):
            PushInformation.objects.create(user=user, subscription=_sub(user_agent=agent))
        client.force_login(user)
        _post(client)

        assert SubscriptionInfo.objects.filter(endpoint=ENDPOINT).count() == 1
        assert PushInformation.objects.filter(user=user).count() == 1

    def test_device_moves_to_the_newest_member(self, client, user, other_user):
        """A device signed up by another member now belongs to whoever saved it last."""
        PushInformation.objects.create(user=other_user, subscription=_sub())
        client.force_login(user)
        _post(client)

        assert list(PushInformation.objects.values_list("user", flat=True)) == [user.id]

    def test_other_devices_are_left_alone(self, client, user):
        """Saving one device doesn't touch the member's other devices."""
        PushInformation.objects.create(user=user, subscription=_sub(endpoint="https://fcm.googleapis.com/laptop"))
        client.force_login(user)
        _post(client)

        assert PushInformation.objects.filter(user=user).count() == 2

    def test_unsubscribe_removes_the_device(self, client, user):
        """Turning notifications off forgets the device."""
        client.force_login(user)
        _post(client)
        assert _post(client, status_type="unsubscribe").status_code == 202

        assert not PushInformation.objects.exists()
        assert not SubscriptionInfo.objects.exists()

    def test_signed_out_is_refused(self, client):
        """Only a signed-in member can save a device."""
        assert _post(client).status_code == 403
        assert not SubscriptionInfo.objects.exists()

    @pytest.mark.parametrize(
        "body",
        [
            "not json",
            json.dumps({"status_type": "subscribe"}),
            json.dumps({"status_type": "subscribe", "subscription": {"endpoint": ENDPOINT}}),
            json.dumps(
                {"status_type": "other", "subscription": {"endpoint": ENDPOINT, "keys": {"auth": "a", "p256dh": "p"}}}
            ),
            json.dumps(
                {
                    "status_type": "subscribe",
                    "subscription": {"endpoint": "http://x", "keys": {"auth": "a", "p256dh": "p"}},
                }
            ),
        ],
    )
    def test_bad_requests_are_refused(self, client, user, body):
        """Broken or unexpected bodies save nothing."""
        client.force_login(user)
        response = client.post(reverse("save_push_subscription"), body, content_type="application/json")

        assert response.status_code == 400
        assert not SubscriptionInfo.objects.exists()

    def test_old_webpush_address_uses_the_same_save(self, client, user):
        """Pages still posting to django-webpush's address reach our save."""
        assert reverse("save_push_subscription") == "/webpush/save_information"


@pytest.mark.django_db
class TestSendingOncePerDevice:
    """Even if a device is saved twice, it only gets the push once."""

    def test_duplicate_rows_send_once(self, user):
        """Two rows for one device mean one push to it; other devices still get theirs."""
        for agent in ("a", "b"):
            PushInformation.objects.create(user=user, subscription=_sub(user_agent=agent))
        PushInformation.objects.create(user=user, subscription=_sub(endpoint="https://fcm.googleapis.com/laptop"))

        with patch(SEND) as send:
            assert send_notification(user, "Title", "Body")

        sent_to = sorted(call.args[0].endpoint for call in send.call_args_list)
        assert sent_to == ["https://fcm.googleapis.com/laptop", ENDPOINT]
        assert json.loads(send.call_args_list[0].args[1]) == {"head": "Title", "body": "Body"}


@pytest.mark.django_db
class TestCleanupMigration:
    """The migration leaves one sign-up per device and member."""

    def test_removes_duplicates_per_member(self, user, other_user):
        """Repeated rows for one member and device shrink to one, keeping the newest device row."""
        for agent in ("a", "b"):
            PushInformation.objects.create(user=user, subscription=_sub(user_agent=agent))
        newest = _sub(user_agent="c")
        PushInformation.objects.create(user=user, subscription=newest)
        PushInformation.objects.create(user=user, subscription=newest)
        laptop = _sub(endpoint="https://fcm.googleapis.com/laptop")
        PushInformation.objects.create(user=other_user, subscription=laptop)

        cleanup.remove_duplicate_push_subscriptions(apps, None)

        assert list(SubscriptionInfo.objects.filter(endpoint=ENDPOINT).values_list("id", flat=True)) == [newest.id]
        assert PushInformation.objects.filter(user=user).count() == 1
        assert PushInformation.objects.filter(user=other_user, subscription=laptop).count() == 1

    def test_shared_device_keeps_both_members(self, user, other_user):
        """A device two members share keeps both; the save view settles it later."""
        PushInformation.objects.create(user=user, subscription=_sub(user_agent="a"))
        PushInformation.objects.create(user=other_user, subscription=_sub(user_agent="b"))

        cleanup.remove_duplicate_push_subscriptions(apps, None)

        assert SubscriptionInfo.objects.count() == 1
        assert set(PushInformation.objects.values_list("user", flat=True)) == {user.id, other_user.id}
