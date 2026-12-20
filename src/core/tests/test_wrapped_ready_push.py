"""Tests for the one-time "Wrapped is ready" push (send_wrapped_ready)."""

from datetime import date
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import CommandError, call_command
from django.urls import reverse
from webpush.models import PushInformation, SubscriptionInfo

from core.notifications.models import SentReminderRecord
from core.tests.test_wrapped import YEAR, _book, _finish

SEND = "core.management.commands.send_wrapped_ready.send_notification"


def _push_on(user) -> None:
    """Give a member a push subscription, as turning on notifications does."""
    sub = SubscriptionInfo.objects.create(browser="safari", endpoint="https://push.example.com/x", auth="a", p256dh="p")
    PushInformation.objects.create(user=user, subscription=sub)


def _run(*args: str) -> str:
    out = StringIO()
    call_command("send_wrapped_ready", *args, stdout=out)
    return out.getvalue()


@pytest.fixture(autouse=True)
def _wrapped_on(settings) -> None:
    settings.WRAPPED_ENABLED = True


@pytest.fixture
def ready(book_club, user, other_user, other_membership, book_club_config):
    """A club that finished a book this year; only the user has notifications on."""
    _finish(book_club, _book("Finished"), user)
    _push_on(user)
    return book_club


@pytest.mark.smoke
class TestWrappedReadyPush:
    """One push per member per club, only when asked to send, never twice."""

    def test_dry_run_sends_nothing_and_shows_the_text(self, ready, user):
        """By default it only reports what it would send."""
        with patch(SEND) as send:
            out = _run()

        send.assert_not_called()
        assert f"Your {YEAR} Wrapped is ready - {ready.name}" in out
        assert "Open until Jan 20." in out
        assert reverse("book_club_wrapped", kwargs={"book_club_id": ready.id, "year": YEAR}) in out
        assert "would send: 1" in out
        assert "no notifications on: 1" in out
        assert "Nothing was sent" in out
        assert not SentReminderRecord.objects.exists()

    def test_send_reaches_members_with_notifications_once(self, ready, user):
        """--send pushes to members with notifications on, links into the club's Wrapped, and never twice."""
        with patch(SEND, return_value=True) as send:
            out = _run("--send")
            again = _run("--send")

        send.assert_called_once()
        member, title, body, url = send.call_args.args
        assert member == user
        assert title == f"Your {YEAR} Wrapped is ready - {ready.name}"
        assert body.endswith("Open until Jan 20.")
        assert url == f"/book-clubs/{ready.id}/wrapped/{YEAR}/"
        assert "sent: 1" in out
        assert "already sent: 1" in again

    def test_failed_send_can_be_retried(self, ready, user):
        """A push that didn't go out isn't recorded, so a later run tries again."""
        with patch(SEND, return_value=False):
            assert "send failed: 1" in _run("--send")
        with patch(SEND, return_value=True):
            assert "sent: 1" in _run("--send")

    def test_one_push_per_club(self, ready, user):
        """A member of two clubs with a recap gets one push for each."""
        from core.models import BookClub  # noqa: PLC0415

        second = BookClub.objects.create_with_admin(name="Second Club", admin_user=user)
        _finish(second, _book("Also finished"), user)
        with patch(SEND, return_value=True) as send:
            _run("--send")

        assert sorted(call.args[1] for call in send.call_args_list) == sorted(
            [f"Your {YEAR} Wrapped is ready - {ready.name}", f"Your {YEAR} Wrapped is ready - Second Club"]
        )

    def test_only_user_tries_it_on_one_person(self, ready, user, other_user):
        """--only-user limits it to one member, to try it on yourself first."""
        _push_on(other_user)
        with patch(SEND, return_value=True) as send:
            _run("--send", "--only-user", other_user.username)

        assert [call.args[0] for call in send.call_args_list] == [other_user]

    def test_clubs_without_a_recap_are_skipped(self, book_club, user, book_club_config):
        """No finished book this year, no push."""
        _push_on(user)
        with patch(SEND) as send:
            out = _run("--send")

        send.assert_not_called()
        assert "0 club(s) with a recap" in out

    def test_refuses_outside_the_season(self, ready):
        """After January 20 there's nothing to announce."""
        with (
            patch("core.services.wrapped.wrapped_today", return_value=date(2027, 1, 21)),
            pytest.raises(CommandError),
        ):
            _run("--send")

    def test_flag_off_reaches_nobody_but_staff(self, settings, ready, user):
        """While Wrapped is off for members, only staff would be told."""
        settings.WRAPPED_ENABLED = False
        with patch(SEND) as send:
            out = _run("--send")

        send.assert_not_called()
        assert "can't open Wrapped" in out

    def test_demo_clubs_are_left_out(self, book_club, user, book_club_config):
        """Clubs from demo sessions don't show up or get pushes."""
        from core.models import BookClub, User  # noqa: PLC0415

        demo = User.objects.create_user(username="demo-1", password="x", is_demo=True)
        demo_club = BookClub.objects.create_with_admin(name="Demo Club", admin_user=demo)
        _finish(demo_club, _book("Demo book"), demo)
        _push_on(demo)
        with patch(SEND) as send:
            out = _run("--send")

        send.assert_not_called()
        assert "Demo Club" not in out
