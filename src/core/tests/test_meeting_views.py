"""Smoke tests for meeting views."""

import datetime
import json
import zoneinfo
from http import HTTPStatus
from unittest.mock import patch

import pytest
from asgiref.sync import sync_to_async
from django.urls import reverse

from core.models import Meeting, MeetingProposal

# ============================================================================
# Meeting Views
# ============================================================================


@pytest.mark.smoke
class TestMeetingListView:
    """Tests for meeting_list_view."""

    def test_unauthenticated(self, client, book_club):
        """Test meeting list view redirects unauthenticated users to login."""
        url = reverse("meeting_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club):
        """Test member can view meeting list."""
        client.force_login(user)
        url = reverse("meeting_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club):
        """Test non-member gets 404 Not Found."""
        client.force_login(other_user)
        url = reverse("meeting_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.smoke
class TestMeetingCreateView:
    """Tests for meeting_create_view."""

    def test_unauthenticated(self, client, book_club):
        """Test create meeting view redirects unauthenticated users to login."""
        url = reverse("meeting_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_admin(self, client, user, book_club):
        """Test admin can view create meeting form."""
        client.force_login(user)
        url = reverse("meeting_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_admin(self, client, other_user, book_club, other_membership):
        """Test non-admin member gets 404 Not Found (lacks manage permission)."""
        client.force_login(other_user)
        url = reverse("meeting_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_post_admin(self, client, user, book_club, meeting_proposal):
        """Test admin can submit create meeting form."""
        client.force_login(user)
        url = reverse("meeting_create", kwargs={"book_club_id": book_club.id})
        response = client.post(
            url,
            data={
                "proposal_id": str(meeting_proposal.id),
                "meeting_at": "2025-12-25 19:00",
                "meeting_location": "Test Location",
            },
        )
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)


@pytest.mark.smoke
class TestMeetingIcsDownloadView:
    """Tests for meeting_ics_download_view."""

    def test_unauthenticated(self, client, book_club, upcoming_meeting):
        """Test ICS download view redirects unauthenticated users to login."""
        url = reverse("meeting_ics_download", kwargs={"book_club_id": book_club.id, "meeting_id": upcoming_meeting.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club, upcoming_meeting):
        """Test member can download ICS file."""
        client.force_login(user)
        url = reverse("meeting_ics_download", kwargs={"book_club_id": book_club.id, "meeting_id": upcoming_meeting.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club, upcoming_meeting):
        """Test non-member gets 404 Not Found."""
        client.force_login(other_user)
        url = reverse("meeting_ics_download", kwargs={"book_club_id": book_club.id, "meeting_id": upcoming_meeting.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.smoke
class TestMeetingDeleteNotification:
    """Tests for the cancellation notification sent by meeting_detail_view DELETE."""

    # 2026-01-15 04:30 UTC is 2026-01-14 08:30 PM PST - a different date *and* time,
    # so a UTC-formatted message cannot accidentally match the expected local string.
    MEETING_AT_UTC = datetime.datetime(2026, 1, 15, 4, 30, tzinfo=datetime.UTC)
    MEETING_TZ = "America/Los_Angeles"

    def _delete_meeting(self, client, user, book_club, book) -> list[str]:
        """Create a meeting in Pacific time, DELETE it, and return the notification bodies."""
        meeting = Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=self.MEETING_AT_UTC,
            meeting_location="Test Location",
            timezone=self.MEETING_TZ,
        )
        client.force_login(user)
        url = reverse("meeting_detail", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})

        with patch("core.notifications.send_notification", return_value=True) as mock_send:
            response = client.delete(url)

        assert response.status_code == HTTPStatus.FOUND
        return [call.args[2] for call in mock_send.call_args_list]

    def test_uses_meeting_local_time(self, client, user, other_user, book_club, book, other_membership):
        """Cancellation notification renders the meeting time in the meeting's timezone."""
        bodies = self._delete_meeting(client, user, book_club, book)

        assert bodies, "expected at least one member to be notified"
        local = self.MEETING_AT_UTC.astimezone(zoneinfo.ZoneInfo(self.MEETING_TZ))
        expected = f"{local.strftime('%B %d')} at {local.strftime('%I:%M %p').lstrip('0')} PST"
        for body in bodies:
            assert expected in body

    def test_does_not_use_utc(self, client, user, other_user, book_club, book, other_membership):
        """Cancellation notification does not leak the UTC date or time (issue #460)."""
        bodies = self._delete_meeting(client, user, book_club, book)

        assert bodies, "expected at least one member to be notified"
        utc_date = self.MEETING_AT_UTC.strftime("%B %d")
        utc_time = self.MEETING_AT_UTC.strftime("%I:%M %p").lstrip("0")
        for body in bodies:
            assert utc_date not in body
            assert utc_time not in body


# ============================================================================
# Meeting Proposal Views
# ============================================================================


@pytest.mark.smoke
class TestMeetingProposalListView:
    """Tests for meeting_proposal_list_view."""

    def test_unauthenticated(self, client, book_club):
        """Test proposal list view redirects unauthenticated users to login."""
        url = reverse("meeting_proposal_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club):
        """Test member can view proposal list."""
        client.force_login(user)
        url = reverse("meeting_proposal_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club):
        """Test non-member gets 404 Not Found."""
        client.force_login(other_user)
        url = reverse("meeting_proposal_list", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND


class TestMeetingProposalHistoryRows:
    """Proposal history lists each finished proposal as one compact row."""

    def test_rows_show_settled_date_or_status(self, client, user, book_club, book, meeting_proposal):
        """Scheduled proposals show the meeting date; closed and canceled ones show their status."""
        meeting_proposal.status = MeetingProposal.Status.SCHEDULED
        meeting_proposal.save(update_fields=["status"])
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=datetime.datetime(2027, 1, 8, 19, 0, tzinfo=datetime.UTC),
            proposal=meeting_proposal,
        )
        for title, status in (
            ("Waiting proposal", MeetingProposal.Status.CLOSED),
            ("Dropped proposal", MeetingProposal.Status.CANCELLED),
        ):
            MeetingProposal.objects.create(
                book_club=book_club,
                created_by=user,
                title=title,
                selected_dates=["2027-01-08"],
                time_start=datetime.time(19, 0),
                time_end=datetime.time(21, 0),
                closes_at=datetime.datetime(2027, 1, 1, tzinfo=datetime.UTC),
                status=status,
            )
        client.force_login(user)
        content = client.get(reverse("meeting_proposal_list", kwargs={"book_club_id": book_club.id})).content.decode()
        assert content.count('data-testid="proposal-history-row"') == 3
        assert "Scheduled for " in content
        assert "Jan 8, 2027" in content
        assert "Closed · awaiting schedule" in content
        assert "Canceled" in content
        detail_url = reverse(
            "meeting_proposal_detail", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        assert f'href="{detail_url}?from=history"' in content
        assert "View Proposal" not in content


@pytest.mark.smoke
class TestMeetingProposalCreateView:
    """Tests for meeting_proposal_create_view."""

    def test_unauthenticated(self, client, book_club):
        """Test create proposal view redirects unauthenticated users to login."""
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_admin(self, client, user, book_club):
        """Test admin can view create proposal form."""
        client.force_login(user)
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_admin(self, client, other_user, book_club, other_membership):
        """Test non-admin gets 403 Forbidden."""
        client.force_login(other_user)
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.get(url)
        assert response.status_code in (HTTPStatus.FOUND, HTTPStatus.FORBIDDEN)

    def test_post_admin(self, client, user, book_club):
        """Test admin can submit create proposal form."""
        client.force_login(user)
        url = reverse("meeting_proposal_create", kwargs={"book_club_id": book_club.id})
        response = client.post(
            url,
            data={
                "title": "Test Proposal",
                "selected_dates": ["2025-12-20", "2025-12-21", "2025-12-22"],
                "time_start": "19:00",
                "time_end": "21:00",
                "closes_at": "2025-12-19 23:59",
            },
        )
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)


@pytest.mark.smoke
class TestMeetingProposalDetailView:
    """Tests for meeting_proposal_detail_view."""

    def test_unauthenticated_get(self, client, book_club, meeting_proposal):
        """Test proposal detail view redirects unauthenticated users to login."""
        url = reverse(
            "meeting_proposal_detail", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club, meeting_proposal):
        """Test member can view proposal detail."""
        client.force_login(user)
        url = reverse(
            "meeting_proposal_detail", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club, meeting_proposal):
        """Test non-member gets 404 Not Found."""
        client.force_login(other_user)
        url = reverse(
            "meeting_proposal_detail", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_delete_member(self, client, user, book_club, meeting_proposal):
        """Test member can delete proposal."""
        client.force_login(user)
        url = reverse(
            "meeting_proposal_detail", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.delete(url)
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)


@pytest.mark.smoke
class TestMeetingProposalManageView:
    """Tests for meeting_proposal_manage_view."""

    def test_unauthenticated(self, client, book_club, meeting_proposal):
        """Test proposal manage view redirects unauthenticated users to login."""
        url = reverse(
            "meeting_proposal_manage", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_get_member(self, client, user, book_club, meeting_proposal):
        """Test member can view proposal manage page."""
        client.force_login(user)
        url = reverse(
            "meeting_proposal_manage", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK

    def test_get_non_member(self, client, other_user, book_club, meeting_proposal):
        """Test non-member gets 404 Not Found."""
        client.force_login(other_user)
        url = reverse(
            "meeting_proposal_manage", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.get(url)
        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.smoke
class TestMeetingProposalAvailabilityUpdateView:
    """Tests for meeting_proposal_availability_update_view."""

    def test_unauthenticated(self, client, book_club, meeting_proposal):
        """Test availability update view redirects unauthenticated users to login."""
        url = reverse(
            "meeting_proposal_availability_update",
            kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id},
        )
        response = client.post(url, data={})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_member(self, client, user, book_club, meeting_proposal):
        """Test member can update availability."""
        client.force_login(user)
        url = reverse(
            "meeting_proposal_availability_update",
            kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id},
        )
        response = client.post(url, data={})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_empty_datetimes_returns_400(self, client, user, book_club, meeting_proposal):
        """Test that empty datetimes returns 400 without server error logging."""
        client.force_login(user)
        url = reverse(
            "meeting_proposal_availability_update",
            kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id},
        )
        # Send Datastar signals with empty datetimes
        response = client.post(
            url,
            data=json.dumps({"datetimes": []}),
            content_type="application/json",
        )
        assert response.status_code == HTTPStatus.BAD_REQUEST
        response_data = response.json()
        assert "error" in response_data


@pytest.mark.smoke
class TestMeetingProposalFinalizeView:
    """Tests for meeting_proposal_finalize_view."""

    def test_unauthenticated(self, client, book_club, meeting_proposal):
        """Test proposal finalize view redirects unauthenticated users to login."""
        url = reverse(
            "meeting_proposal_finalize", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.post(url, data={})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    def test_post_admin(self, client, user, book_club, meeting_proposal):
        """Test admin can finalize proposal."""
        client.force_login(user)
        url = reverse(
            "meeting_proposal_finalize", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.post(url, data={"selected_datetime": "2025-12-25 19:00"})
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND, HTTPStatus.BAD_REQUEST)

    def test_post_non_member(self, client, other_user, book_club, meeting_proposal):
        """Test non-member gets 404 Not Found."""
        client.force_login(other_user)
        url = reverse(
            "meeting_proposal_finalize", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.post(url, data={})
        assert response.status_code == HTTPStatus.NOT_FOUND


# ============================================================================
# Async SSE Stream View
# ============================================================================


@pytest.mark.smoke
class TestMeetingProposalUpdatesStream:
    """Tests for meeting_proposal_updates_stream (async SSE view)."""

    def test_unauthenticated(self, client, book_club, meeting_proposal):
        """Test SSE stream redirects unauthenticated users to login."""
        url = reverse(
            "meeting_proposal_updates", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = client.get(url)
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url

    @pytest.mark.asyncio
    @pytest.mark.xfail(reason="SQLite database locks with concurrent async tests in xdist")
    async def test_authenticated_member(self, async_client, user, book_club, meeting_proposal):
        """Test SSE stream connects successfully for authenticated member."""
        await sync_to_async(async_client.force_login)(user)
        url = reverse(
            "meeting_proposal_updates", kwargs={"book_club_id": book_club.id, "proposal_id": meeting_proposal.id}
        )
        response = await async_client.get(url)
        assert response.status_code == HTTPStatus.OK
        assert "text/event-stream" in response["Content-Type"]
