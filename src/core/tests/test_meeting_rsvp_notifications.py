"""Tests for telling a meeting's organizer about RSVPs (issue #567)."""

from unittest import mock

import pytest
from django.urls import reverse

from core.models import MeetingRSVP
from core.notifications import NotificationType
from core.notifications.messages import get_message


def _rsvp_url(meeting) -> str:
    return reverse("meeting_rsvp", kwargs={"book_club_id": meeting.book_club_id, "meeting_id": meeting.id})


@pytest.mark.django_db
class TestMeetingRSVPOrganizerNotification:
    """The meeting's organizer (the member leading it) hears when someone answers."""

    @pytest.fixture
    def notify(self):
        """Patch out sending so tests can see who would be notified."""
        with mock.patch("core.models.notify_user") as notify:
            yield notify

    @staticmethod
    def _rsvp_calls(notify: mock.MagicMock) -> list:
        """Only the RSVP notifications (adding members to the club sends its own)."""
        return [c for c in notify.call_args_list if c.args[1] == NotificationType.MEETING_RSVP]

    def _answer(self, capture, meeting, user, response) -> MeetingRSVP:
        with capture(execute=True):
            return MeetingRSVP.objects.set_response(meeting, user, response)

    def test_first_answer_notifies_organizer(
        self, notify, django_capture_on_commit_callbacks, upcoming_meeting, user, other_user, other_membership
    ):
        """A member's first answer sends one notification to the organizer."""
        rsvp = self._answer(django_capture_on_commit_callbacks, upcoming_meeting, other_user, "going")
        (call,) = self._rsvp_calls(notify)
        organizer, kind, context = call.args
        assert organizer == user == upcoming_meeting.in_charge_user
        assert kind == NotificationType.MEETING_RSVP
        assert context["rsvp"] == rsvp
        assert context["changed"] is False

    def test_changed_answer_notifies_again(
        self, notify, django_capture_on_commit_callbacks, upcoming_meeting, other_user, other_membership
    ):
        """Changing to a different answer notifies again, marked as a change."""
        self._answer(django_capture_on_commit_callbacks, upcoming_meeting, other_user, "going")
        self._answer(django_capture_on_commit_callbacks, upcoming_meeting, other_user, "not_going")
        calls = self._rsvp_calls(notify)
        assert len(calls) == 2
        assert calls[-1].args[2]["changed"] is True

    def test_same_answer_again_is_quiet(
        self, notify, django_capture_on_commit_callbacks, upcoming_meeting, other_user, other_membership
    ):
        """Tapping the answer you already gave doesn't notify again."""
        self._answer(django_capture_on_commit_callbacks, upcoming_meeting, other_user, "maybe")
        self._answer(django_capture_on_commit_callbacks, upcoming_meeting, other_user, "maybe")
        assert len(self._rsvp_calls(notify)) == 1

    def test_organizer_answering_own_meeting_is_quiet(
        self, notify, django_capture_on_commit_callbacks, upcoming_meeting, user
    ):
        """The organizer isn't notified about their own answer."""
        self._answer(django_capture_on_commit_callbacks, upcoming_meeting, user, "going")
        assert self._rsvp_calls(notify) == []

    def test_organizer_who_left_club_is_not_notified(
        self, notify, django_capture_on_commit_callbacks, upcoming_meeting, user, other_user, other_membership
    ):
        """If the organizer is no longer in the club, nothing is sent."""
        upcoming_meeting.book_club.memberships.filter(user=user).delete()
        self._answer(django_capture_on_commit_callbacks, upcoming_meeting, other_user, "going")
        assert self._rsvp_calls(notify) == []

    def test_answer_from_web_notifies(
        self, notify, django_capture_on_commit_callbacks, client, upcoming_meeting, other_user, other_membership
    ):
        """Answering through the RSVP form notifies the organizer."""
        client.force_login(other_user)
        with django_capture_on_commit_callbacks(execute=True):
            client.post(_rsvp_url(upcoming_meeting), {"response": "going"})
        assert len(self._rsvp_calls(notify)) == 1

    @pytest.mark.parametrize(
        ("response", "changed", "phrase"),
        [
            ("going", False, "otheruser is going to the meeting on"),
            ("maybe", False, "otheruser might come to the meeting on"),
            ("not_going", False, "otheruser can't make it to the meeting on"),
            ("going", True, "otheruser is now going to the meeting on"),
            ("not_going", True, "otheruser now can't make it to the meeting on"),
        ],
    )
    def test_message(self, upcoming_meeting, other_user, response, changed, phrase):
        """The message names who answered, what they said, and links to the Meetings tab."""
        rsvp = MeetingRSVP(meeting=upcoming_meeting, user=other_user, response=response)
        message = get_message(
            NotificationType.MEETING_RSVP,
            {"rsvp": rsvp, "meeting": upcoming_meeting, "book_club": upcoming_meeting.book_club, "changed": changed},
        )
        assert message.title == f"RSVP - {upcoming_meeting.book_club.name}"
        assert message.body.startswith(phrase)
        assert message.url == f"/book-clubs/{upcoming_meeting.book_club_id}/#meetings"


@pytest.mark.django_db
class TestMeetingRSVPNotificationToggle:
    """Organizers can turn RSVP notifications off in Notification Settings."""

    @pytest.fixture
    def notify(self):
        """Patch out sending so tests can see who would be notified."""
        with mock.patch("core.models.notify_user") as notify:
            yield notify

    def _rsvp_calls(self, notify: mock.MagicMock) -> list:
        return [c for c in notify.call_args_list if c.args[1] == NotificationType.MEETING_RSVP]

    def test_on_by_default(self, user):
        """Existing and new members get RSVP notifications unless they turn them off."""
        assert user.notify_meeting_rsvp is True

    def test_turned_off_sends_nothing(
        self, notify, django_capture_on_commit_callbacks, user, upcoming_meeting, other_user, other_membership
    ):
        """An organizer who turned RSVP notifications off isn't notified."""
        user.notify_meeting_rsvp = False
        user.save(update_fields=["notify_meeting_rsvp"])
        with django_capture_on_commit_callbacks(execute=True):
            MeetingRSVP.objects.set_response(upcoming_meeting, other_user, "going")
        assert self._rsvp_calls(notify) == []

    def test_settings_page_shows_and_saves_toggle(self, client, user, upcoming_meeting):
        """A meeting leader's Notification Settings page has the switch, and saving it turns it off and on again."""
        client.force_login(user)
        url = reverse("account_notifications")
        content = client.get(url).content.decode()
        assert 'name="notify_meeting_rsvp"' in content
        assert "Meeting RSVPs" in content
        client.post(url, {"notify_sticker_awarded": "on"})
        user.refresh_from_db()
        assert user.notify_meeting_rsvp is False
        assert user.notify_sticker_awarded is True
        client.post(url, {"notify_sticker_awarded": "on", "notify_meeting_rsvp": "on"})
        user.refresh_from_db()
        assert user.notify_meeting_rsvp is True

    def test_settings_page_hides_toggle_from_members_who_never_led_a_meeting(self, client, other_user, upcoming_meeting):
        """Members who have never led a meeting never get RSVP notifications, so they don't see the switch."""
        client.force_login(other_user)
        content = client.get(reverse("account_notifications")).content.decode()
        assert 'name="notify_meeting_rsvp"' not in content
        assert "Meeting RSVPs" not in content
        assert 'name="notify_sticker_awarded"' in content

    def test_saving_without_the_toggle_keeps_the_rsvp_choice(self, client, other_user):
        """Saving the other switches doesn't turn RSVP notifications off for someone who can't see that switch."""
        client.force_login(other_user)
        client.post(reverse("account_notifications"), {"notify_sticker_awarded": "on"})
        other_user.refresh_from_db()
        assert other_user.notify_meeting_rsvp is True
