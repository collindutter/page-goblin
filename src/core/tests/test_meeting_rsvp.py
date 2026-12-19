"""Tests for meeting RSVPs (issue #383)."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import MeetingRSVP


def _rsvp_url(meeting) -> str:
    return reverse("meeting_rsvp", kwargs={"book_club_id": meeting.book_club_id, "meeting_id": meeting.id})


def _club_url(book_club) -> str:
    return reverse("book_club_detail", kwargs={"book_club_id": book_club.id})


@pytest.mark.django_db
class TestMeetingRSVPModel:
    """Tests for MeetingRSVP and its manager."""

    def test_set_response_creates_rsvp(self, upcoming_meeting, user):
        """A first answer creates one RSVP."""
        rsvp = MeetingRSVP.objects.set_response(upcoming_meeting, user, MeetingRSVP.Response.GOING)
        assert rsvp.response == MeetingRSVP.Response.GOING
        assert MeetingRSVP.objects.filter(meeting=upcoming_meeting, user=user).count() == 1

    def test_set_response_replaces_earlier_answer(self, upcoming_meeting, user):
        """Changing an answer updates the same RSVP instead of adding another."""
        MeetingRSVP.objects.set_response(upcoming_meeting, user, MeetingRSVP.Response.GOING)
        MeetingRSVP.objects.set_response(upcoming_meeting, user, MeetingRSVP.Response.NOT_GOING)
        rsvps = MeetingRSVP.objects.filter(meeting=upcoming_meeting, user=user)
        assert rsvps.count() == 1
        assert rsvps.get().response == MeetingRSVP.Response.NOT_GOING

    def test_set_response_rejects_unknown_value(self, upcoming_meeting, user):
        """An unknown answer raises instead of being saved."""
        with pytest.raises(ValueError, match="Invalid RSVP response"):
            MeetingRSVP.objects.set_response(upcoming_meeting, user, "definitely")
        assert not MeetingRSVP.objects.exists()

    def test_rsvps_by_response_groups_and_sorts(self, upcoming_meeting, user, other_user, other_membership):
        """RSVPs are grouped by answer and sorted by username."""
        MeetingRSVP.objects.set_response(upcoming_meeting, user, MeetingRSVP.Response.GOING)
        MeetingRSVP.objects.set_response(upcoming_meeting, other_user, MeetingRSVP.Response.GOING)
        groups = upcoming_meeting.rsvps_by_response()
        assert [r.user.username for r in groups["going"]] == ["otheruser", "testuser"]
        assert groups["maybe"] == []
        assert groups["not_going"] == []

    def test_rsvp_for(self, upcoming_meeting, user, other_user):
        """rsvp_for returns the user's own answer, or None."""
        MeetingRSVP.objects.set_response(upcoming_meeting, user, MeetingRSVP.Response.MAYBE)
        assert upcoming_meeting.rsvp_for(user).response == MeetingRSVP.Response.MAYBE
        assert upcoming_meeting.rsvp_for(other_user) is None


@pytest.mark.django_db
class TestMeetingRSVPView:
    """Tests for meeting_rsvp_view."""

    def test_unauthenticated_redirects_to_login(self, client, upcoming_meeting):
        """Signed-out visitors are sent to login and nothing is saved."""
        response = client.post(_rsvp_url(upcoming_meeting), {"response": "going"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url
        assert not MeetingRSVP.objects.exists()

    def test_get_not_allowed(self, client, user, upcoming_meeting):
        """Only POST is accepted."""
        client.force_login(user)
        response = client.get(_rsvp_url(upcoming_meeting))
        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED

    def test_member_can_rsvp(self, client, other_user, other_membership, upcoming_meeting):
        """A regular member can answer and is sent back to the Meetings tab."""
        client.force_login(other_user)
        response = client.post(_rsvp_url(upcoming_meeting), {"response": "going"})
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{_club_url(upcoming_meeting.book_club)}#meetings"
        rsvp = MeetingRSVP.objects.get(meeting=upcoming_meeting, user=other_user)
        assert rsvp.response == MeetingRSVP.Response.GOING

    def test_member_can_change_answer(self, client, user, upcoming_meeting):
        """Answering again replaces the earlier answer."""
        client.force_login(user)
        client.post(_rsvp_url(upcoming_meeting), {"response": "going"})
        client.post(_rsvp_url(upcoming_meeting), {"response": "not_going"})
        rsvps = MeetingRSVP.objects.filter(meeting=upcoming_meeting, user=user)
        assert rsvps.count() == 1
        assert rsvps.get().response == MeetingRSVP.Response.NOT_GOING

    def test_invalid_response_rejected(self, client, user, upcoming_meeting):
        """An unknown answer returns 400 and saves nothing."""
        client.force_login(user)
        response = client.post(_rsvp_url(upcoming_meeting), {"response": "definitely"})
        assert response.status_code == HTTPStatus.BAD_REQUEST
        assert not MeetingRSVP.objects.exists()

    def test_non_member_gets_404(self, client, other_user, upcoming_meeting):
        """Someone outside the club can't RSVP."""
        client.force_login(other_user)
        response = client.post(_rsvp_url(upcoming_meeting), {"response": "going"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not MeetingRSVP.objects.exists()

    def test_meeting_from_other_club_gets_404(self, client, user, upcoming_meeting):
        """A meeting id paired with the wrong club id is not found."""
        from core.models import BookClub  # noqa: PLC0415

        other_club = BookClub.objects.create_with_admin(name="Other Club", admin_user=user)
        client.force_login(user)
        url = reverse("meeting_rsvp", kwargs={"book_club_id": other_club.id, "meeting_id": upcoming_meeting.id})
        response = client.post(url, {"response": "going"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not MeetingRSVP.objects.exists()

    def test_past_meeting_not_saved(self, client, user, meeting):
        """A meeting that already happened can't take new RSVPs."""
        client.force_login(user)
        response = client.post(_rsvp_url(meeting), {"response": "going"})
        assert response.status_code == HTTPStatus.FOUND
        assert not MeetingRSVP.objects.exists()


@pytest.mark.django_db
class TestMeetingsTabRSVP:
    """Tests for the RSVP controls on the club's Meetings tab."""

    def test_tab_shows_rsvp_buttons_and_empty_summary(self, client, user, upcoming_meeting):
        """With no answers yet, the card shows the three choices and an empty note."""
        client.force_login(user)
        response = client.get(_club_url(upcoming_meeting.book_club))
        content = response.content.decode()
        assert _rsvp_url(upcoming_meeting) in content
        assert 'value="going"' in content
        assert 'value="maybe"' in content
        assert 'value="not_going"' in content
        assert "No one has answered yet." in content

    def test_tab_marks_my_answer_and_lists_names(self, client, user, other_user, other_membership, upcoming_meeting):
        """The member's own answer is pressed and everyone's answers are listed by name."""
        MeetingRSVP.objects.set_response(upcoming_meeting, user, MeetingRSVP.Response.MAYBE)
        MeetingRSVP.objects.set_response(upcoming_meeting, other_user, MeetingRSVP.Response.GOING)
        client.force_login(user)
        response = client.get(_club_url(upcoming_meeting.book_club))
        content = response.content.decode()
        maybe_button = content[content.index('value="maybe"') : content.index("Maybe\n")]
        going_button = content[content.index('value="going"') : content.index('value="maybe"')]
        assert 'aria-pressed="true"' in maybe_button
        assert 'aria-pressed="false"' in going_button
        assert "Going (1):" in content
        assert "Maybe (1):" in content
        assert "No one has answered yet." not in content
        summary = content[content.index("data-rsvp-summary") :]
        assert summary.index("otheruser") < summary.index("Maybe (1):") < summary.index("testuser")


def _meeting_url(meeting) -> str:
    return reverse("meeting_detail", kwargs={"book_club_id": meeting.book_club_id, "meeting_id": meeting.id})


@pytest.mark.django_db
class TestMeetingPageRSVP:
    """Tests for the RSVP controls on a meeting's own page."""

    def test_regular_member_sees_buttons_and_answers(
        self, client, user, other_user, other_membership, upcoming_meeting
    ):
        """A regular member sees the three choices, their own answer pressed, and everyone's answers."""
        MeetingRSVP.objects.set_response(upcoming_meeting, user, MeetingRSVP.Response.GOING)
        MeetingRSVP.objects.set_response(upcoming_meeting, other_user, MeetingRSVP.Response.NOT_GOING)
        client.force_login(other_user)
        content = client.get(_meeting_url(upcoming_meeting)).content.decode()
        assert _rsvp_url(upcoming_meeting) in content
        assert 'name="from" value="meeting"' in content
        not_going_button = content[content.index('value="not_going"') : content.index("Can't go\n")]
        assert 'aria-pressed="true"' in not_going_button
        assert "Going (1):" in content
        assert "Can't go (1):" in content

    def test_no_answers_yet(self, client, user, upcoming_meeting):
        """With no answers, the page says so."""
        client.force_login(user)
        content = client.get(_meeting_url(upcoming_meeting)).content.decode()
        assert "Are you going?" in content
        assert "No one has answered yet." in content

    def test_past_meeting_has_no_buttons(self, client, user, meeting):
        """A meeting that already happened shows no RSVP buttons."""
        client.force_login(user)
        content = client.get(_meeting_url(meeting)).content.decode()
        assert "Are you going?" not in content
        assert _rsvp_url(meeting) not in content

    def test_answer_from_meeting_page_returns_there(self, client, other_user, other_membership, upcoming_meeting):
        """Answering on the meeting page saves it and sends the member back to that page."""
        client.force_login(other_user)
        response = client.post(_rsvp_url(upcoming_meeting), {"response": "maybe", "from": "meeting"})
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{_meeting_url(upcoming_meeting)}#rsvp-{upcoming_meeting.id}"
        assert upcoming_meeting.rsvp_for(other_user).response == MeetingRSVP.Response.MAYBE

    def test_unknown_from_goes_to_meetings_tab(self, client, user, upcoming_meeting):
        """Any other ``from`` value falls back to the Meetings tab, so it can't redirect elsewhere."""
        client.force_login(user)
        response = client.post(_rsvp_url(upcoming_meeting), {"response": "going", "from": "https://evil.example"})
        assert response.url == f"{_club_url(upcoming_meeting.book_club)}#meetings"

    def test_past_meeting_from_meeting_page_returns_there(self, client, user, meeting):
        """A late answer from the meeting page isn't saved and still returns to that page."""
        client.force_login(user)
        response = client.post(_rsvp_url(meeting), {"response": "going", "from": "meeting"})
        assert response.url.startswith(_meeting_url(meeting))
        assert not MeetingRSVP.objects.exists()


@pytest.mark.django_db
class TestMeetingsTabCard:
    """Each upcoming meeting card opens the meeting page and keeps RSVP, Add to Calendar and a View meeting button."""

    @staticmethod
    def _card(content: str) -> str:
        start = content.index('data-testid="meeting-card"')
        return content[start : content.index("</article>", start)]

    def test_card_title_links_to_meeting_page(self, client, other_user, other_membership, upcoming_meeting):
        """The card's title is the link to the meeting page, for a member without meeting rights too."""
        client.force_login(other_user)
        card = self._card(client.get(_club_url(upcoming_meeting.book_club)).content.decode())
        link = card[card.index('data-testid="meeting-card-link"') - 200 :]
        assert _meeting_url(upcoming_meeting) in link[:300]
        assert upcoming_meeting.book.title in link[:400]

    def test_card_has_visible_view_meeting_button(self, client, other_user, other_membership, upcoming_meeting):
        """A visible View meeting button opens the meeting page, so the card tap isn't the only way in."""
        client.force_login(other_user)
        card = self._card(client.get(_club_url(upcoming_meeting.book_club)).content.decode())
        button = card[card.index('data-testid="meeting-view-link"') - 200 :]
        assert _meeting_url(upcoming_meeting) in button[:300]
        assert "View meeting" in button[:400]

    def test_card_keeps_only_rsvp_calendar_and_view(self, client, other_user, other_membership, upcoming_meeting):
        """The card keeps RSVP, Add to Calendar and View meeting; Details, View Book and notes buttons are gone."""
        client.force_login(other_user)
        card = self._card(client.get(_club_url(upcoming_meeting.book_club)).content.decode())
        assert f'id="rsvp-{upcoming_meeting.id}"' in card
        assert "Add to Calendar" in card
        assert 'data-testid="meeting-details-link"' not in card
        assert 'data-testid="meeting-notes-link"' not in card
        assert "View Book" not in card

    def test_regular_member_can_open_meeting_page(self, client, other_user, other_membership, upcoming_meeting):
        """The page the link opens loads for a regular member, without the edit sections."""
        client.force_login(other_user)
        response = client.get(_meeting_url(upcoming_meeting))
        content = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert "Are you going?" in content
        assert "Edit Meeting" not in content
