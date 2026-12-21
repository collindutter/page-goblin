"""Tests for the morning-after reminder to rate where a meeting was held."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.urls import reverse

from core.models import Meeting, MeetingPlaceRating, MeetingRSVP
from core.notifications import NotificationType
from core.notifications.messages import get_message
from core.notifications.models import SentReminderRecord

pytestmark = pytest.mark.django_db

# A Thursday 7 PM meeting in Los Angeles (Fri 03:00 UTC). Its reminder is Fri 10 AM Los Angeles = Fri 18:00 UTC.
MEETING_AT = datetime(2040, 6, 15, 2, 0, tzinfo=UTC)
REMINDER_AT = datetime(2040, 6, 15, 17, 0, tzinfo=UTC)
NOTIFY = "core.management.commands.process_reminders.notify_user"


def _run_at(now: datetime) -> tuple[list, str]:
    """Run process_reminders as if it were ``now`` and return the rate-place calls and output."""
    out = StringIO()
    with (
        patch("django.utils.timezone.now", return_value=now),
        patch(NOTIFY, return_value=True) as notify,
    ):
        call_command("process_reminders", stdout=out)
    calls = [c for c in notify.call_args_list if c.args[1] == NotificationType.RATE_PLACE_AFTER_MEETING]
    return calls, out.getvalue()


@pytest.fixture
def held_meeting(book_club, book, user, other_membership):
    """A meeting at a cafe in Los Angeles time, already over."""
    return Meeting.objects.create(
        book_club=book_club,
        book=book,
        in_charge_user=user,
        meeting_at=MEETING_AT,
        meeting_location="Corner Cafe",
        timezone="America/Los_Angeles",
    )


class TestReminderTime:
    """Meeting.rate_place_reminder_at is 10 AM the next local day."""

    def test_next_morning_in_meeting_timezone(self, held_meeting):
        """7 PM Thursday in Los Angeles asks at 10 AM Friday Los Angeles time."""
        assert held_meeting.rate_place_reminder_at == datetime(2040, 6, 15, 17, 0, tzinfo=UTC)

    def test_unknown_timezone_falls_back_to_utc(self, held_meeting):
        """An empty or unknown timezone uses UTC."""
        held_meeting.timezone = "Not/AZone"
        assert held_meeting.rate_place_reminder_at == datetime(2040, 6, 16, 10, 0, tzinfo=UTC)


class TestRatePlaceReminders:
    """process_reminders asks members to rate the place the morning after."""

    def test_not_sent_before_the_morning_after(self, held_meeting):
        """Nothing goes out the evening of the meeting."""
        calls, _ = _run_at(REMINDER_AT - timedelta(minutes=1))
        assert calls == []

    def test_sent_to_every_member_the_morning_after(self, held_meeting, user, other_user):
        """Both members get it at 10 AM the next day, and the output counts it."""
        calls, out = _run_at(REMINDER_AT + timedelta(minutes=5))

        assert {c.args[0] for c in calls} == {user, other_user}
        assert calls[0].args[2] == {"meeting": held_meeting, "book_club": held_meeting.book_club}
        assert "2 rate place" in out

    def test_sent_only_once(self, held_meeting):
        """A second run doesn't send it again."""
        _run_at(REMINDER_AT + timedelta(minutes=5))
        calls, _ = _run_at(REMINDER_AT + timedelta(hours=3))

        assert calls == []
        assert SentReminderRecord.objects.filter(notification_type="rate_place_after_meeting").count() == 2

    def test_skips_members_who_already_rated(self, held_meeting, user, other_user):
        """Someone who already rated the place isn't asked."""
        MeetingPlaceRating.objects.create(meeting=held_meeting, user=user, rating=4)

        calls, _ = _run_at(REMINDER_AT + timedelta(minutes=5))

        assert [c.args[0] for c in calls] == [other_user]

    def test_skips_members_who_turned_the_reminder_off(self, held_meeting, user, other_user):
        """Someone who switched the reminder off in Notification Settings isn't asked."""
        user.notify_rate_place = False
        user.save(update_fields=["notify_rate_place"])

        calls, _ = _run_at(REMINDER_AT + timedelta(minutes=5))

        assert [c.args[0] for c in calls] == [other_user]

    def test_skips_members_who_said_they_cant_go(self, held_meeting, user, other_user):
        """Someone who answered Can't go isn't asked; Maybe still is."""
        MeetingRSVP.objects.set_response(held_meeting, other_user, MeetingRSVP.Response.NOT_GOING)
        MeetingRSVP.objects.set_response(held_meeting, user, MeetingRSVP.Response.MAYBE)

        calls, _ = _run_at(REMINDER_AT + timedelta(minutes=5))

        assert [c.args[0] for c in calls] == [user]

    @pytest.mark.parametrize("location", ["", "   "])
    def test_skips_meetings_without_a_place(self, held_meeting, location):
        """No place, no reminder."""
        held_meeting.meeting_location = location
        held_meeting.save()

        calls, _ = _run_at(REMINDER_AT + timedelta(minutes=5))

        assert calls == []

    def test_not_sent_once_the_grace_period_is_over(self, held_meeting):
        """Two days after the send time, an old meeting is left alone."""
        calls, _ = _run_at(REMINDER_AT + timedelta(days=2, minutes=1))
        assert calls == []

    def test_still_sent_late_within_the_grace_period(self, held_meeting, user, other_user):
        """If the scheduler was down in the morning, it still goes out later that day."""
        calls, _ = _run_at(REMINDER_AT + timedelta(hours=30))
        assert {c.args[0] for c in calls} == {user, other_user}

    def test_dry_run_sends_nothing(self, held_meeting):
        """--dry-run reports without sending or recording."""
        out = StringIO()
        with (
            patch("django.utils.timezone.now", return_value=REMINDER_AT + timedelta(minutes=5)),
            patch(NOTIFY) as notify,
        ):
            call_command("process_reminders", "--dry-run", stdout=out)

        assert "Would send RATE_PLACE_AFTER_MEETING" in out.getvalue()
        notify.assert_not_called()
        assert not SentReminderRecord.objects.exists()


class TestMessage:
    """The notification's words and link."""

    def test_message_names_place_and_links_to_meeting(self, held_meeting):
        """Title names the place and club; the link opens the meeting page with the rating form open."""
        message = get_message(
            NotificationType.RATE_PLACE_AFTER_MEETING,
            {"meeting": held_meeting, "book_club": held_meeting.book_club},
        )

        assert message.title == f"How was Corner Cafe? - {held_meeting.book_club.name}"
        assert held_meeting.book.title in message.body
        assert message.url == f"/book-clubs/{held_meeting.book_club.id}/meetings/{held_meeting.id}/?rate=1#place-rating"


class TestReminderSwitch:
    """The reminder has an on/off switch in Notification Settings (issue #647)."""

    def test_on_by_default(self, user):
        """Everyone gets the reminder unless they turn it off."""
        assert user.notify_rate_place is True

    def test_settings_page_shows_and_saves_the_switch(self, client, user):
        """Notification Settings has the switch, and saving turns it off and on again."""
        client.force_login(user)
        url = reverse("account_notifications")
        content = client.get(url).content.decode()
        assert 'name="notify_rate_place"' in content
        assert "Rate the place" in content

        client.post(url, {"notify_sticker_awarded": "on"})
        user.refresh_from_db()
        assert user.notify_rate_place is False

        client.post(url, {"notify_sticker_awarded": "on", "notify_rate_place": "on"})
        user.refresh_from_db()
        assert user.notify_rate_place is True
