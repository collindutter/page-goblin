"""Tests for members' private meeting notes.

The core promise is privacy: a member's notes are only ever shown to that member. No other
member, club admin, site superuser, Django admin page or MCP tool can read them.
"""

from http import HTTPStatus

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.urls import reverse

from core.models import BookClub, Meeting, MeetingNote

User = get_user_model()

ADMIN_NOTE = "Admin private: I skipped chapter nine"
MEMBER_NOTE = "Member private: the ending made me cry"


def _detail_url(meeting: Meeting) -> str:
    return reverse("meeting_detail", kwargs={"book_club_id": meeting.book_club_id, "meeting_id": meeting.id})


def _note_url(meeting: Meeting, book_club_id=None) -> str:
    return reverse(
        "meeting_note",
        kwargs={"book_club_id": book_club_id or meeting.book_club_id, "meeting_id": meeting.id},
    )


# ============================================================================
# Model and manager
# ============================================================================


class TestMeetingNoteManager:
    """Tests for MeetingNote.objects helpers."""

    def test_save_for_creates_then_updates_one_note(self, meeting, user, membership):
        """Saving twice keeps one note per member per meeting and stores the latest text."""
        MeetingNote.objects.save_for(meeting, user, "first")
        MeetingNote.objects.save_for(meeting, user, "second")
        assert MeetingNote.objects.count() == 1
        assert MeetingNote.objects.body_for(meeting, user) == "second"

    def test_save_for_blank_clears_note(self, meeting, user, membership):
        """Blank or whitespace-only text deletes the note."""
        MeetingNote.objects.save_for(meeting, user, "something")
        assert MeetingNote.objects.save_for(meeting, user, "   \n ") is None
        assert not MeetingNote.objects.exists()

    def test_save_for_keeps_line_breaks(self, meeting, user, membership):
        """Notes keep the member's own formatting, including line breaks."""
        MeetingNote.objects.save_for(meeting, user, "- one\n- two\n")
        assert MeetingNote.objects.body_for(meeting, user) == "- one\n- two\n"

    def test_for_user_only_returns_own_notes(self, meeting, user, other_user, membership, other_membership):
        """for_user never returns another member's note."""
        MeetingNote.objects.save_for(meeting, user, ADMIN_NOTE)
        MeetingNote.objects.save_for(meeting, other_user, MEMBER_NOTE)
        assert [n.body for n in MeetingNote.objects.for_user(other_user)] == [MEMBER_NOTE]
        assert MeetingNote.objects.body_for(meeting, other_user) == MEMBER_NOTE
        assert MeetingNote.objects.body_for(meeting, user) == ADMIN_NOTE

    def test_unique_per_member_and_meeting(self, meeting, user, membership):
        """The database rejects a second note row for the same member and meeting."""
        MeetingNote.objects.create(meeting=meeting, user=user, body="a")
        with pytest.raises(IntegrityError):
            MeetingNote.objects.create(meeting=meeting, user=user, body="b")

    def test_str_never_contains_note_text(self, meeting, user, membership):
        """The string form (used in logs and admin pickers) does not leak the note."""
        note = MeetingNote.objects.save_for(meeting, user, ADMIN_NOTE)
        assert ADMIN_NOTE not in str(note)

    def test_deleted_with_meeting(self, meeting, user, membership):
        """Cancelling a meeting removes its notes."""
        MeetingNote.objects.save_for(meeting, user, "x")
        meeting.delete()
        assert not MeetingNote.objects.exists()

    def test_deleted_with_user(self, meeting, other_user, other_membership):
        """Deleting an account removes that member's notes."""
        MeetingNote.objects.save_for(meeting, other_user, "x")
        other_user.delete()
        assert not MeetingNote.objects.exists()


# ============================================================================
# Saving notes
# ============================================================================


class TestMeetingNoteView:
    """Tests for meeting_note_view."""

    def test_unauthenticated_redirects_to_login(self, client, meeting):
        """Anonymous users are sent to log in and nothing is saved."""
        response = client.post(_note_url(meeting), {"body": "hi"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url
        assert not MeetingNote.objects.exists()

    def test_get_not_allowed(self, client, user, membership, meeting):
        """The notes endpoint only accepts POST."""
        client.force_login(user)
        assert client.get(_note_url(meeting)).status_code == HTTPStatus.METHOD_NOT_ALLOWED

    def test_member_saves_notes_on_past_meeting(self, client, other_user, other_membership, meeting):
        """A regular member can write notes after the meeting has happened."""
        client.force_login(other_user)
        response = client.post(_note_url(meeting), {"body": MEMBER_NOTE})
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == _detail_url(meeting) + "#my-notes"
        assert MeetingNote.objects.body_for(meeting, other_user) == MEMBER_NOTE

    def test_member_saves_notes_on_upcoming_meeting(self, client, other_user, other_membership, upcoming_meeting):
        """A regular member can write notes before the meeting."""
        client.force_login(other_user)
        client.post(_note_url(upcoming_meeting), {"body": MEMBER_NOTE})
        assert MeetingNote.objects.body_for(upcoming_meeting, other_user) == MEMBER_NOTE

    def test_edit_then_clear(self, client, other_user, other_membership, meeting):
        """Saving again replaces the text, and saving blank clears it."""
        client.force_login(other_user)
        client.post(_note_url(meeting), {"body": "first"})
        client.post(_note_url(meeting), {"body": "second"})
        assert MeetingNote.objects.body_for(meeting, other_user) == "second"
        client.post(_note_url(meeting), {"body": ""})
        assert not MeetingNote.objects.exists()

    def test_too_long_is_rejected(self, client, other_user, other_membership, meeting):
        """Text over the limit is not saved and the existing note is kept."""
        client.force_login(other_user)
        client.post(_note_url(meeting), {"body": "keep me"})
        response = client.post(_note_url(meeting), {"body": "x" * (MeetingNote.MAX_LENGTH + 1)}, follow=True)
        assert MeetingNote.objects.body_for(meeting, other_user) == "keep me"
        assert "weren&#x27;t saved" in response.content.decode()

    def test_non_member_cannot_save(self, client, other_user, meeting):
        """Someone outside the club gets a 404 and nothing is saved."""
        client.force_login(other_user)
        assert client.post(_note_url(meeting), {"body": "x"}).status_code == HTTPStatus.NOT_FOUND
        assert not MeetingNote.objects.exists()

    def test_meeting_from_another_club_is_404(self, client, user, other_user, membership, meeting):
        """A meeting id paired with a different club the user belongs to is not found."""
        other_club = BookClub.objects.create_with_admin(name="Other Club", admin_user=other_user)
        other_club.add_member(user=user, added_by_user=other_user)
        client.force_login(user)
        response = client.post(_note_url(meeting, book_club_id=other_club.id), {"body": "x"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not MeetingNote.objects.exists()

    def test_cannot_write_as_someone_else(self, client, user, other_user, membership, other_membership, meeting):
        """Extra form fields naming another user are ignored; the note belongs to the poster."""
        client.force_login(other_user)
        client.post(_note_url(meeting), {"body": MEMBER_NOTE, "user": str(user.id), "user_id": str(user.id)})
        assert MeetingNote.objects.get().user == other_user

    def test_cannot_overwrite_someone_elses_note(self, client, user, other_user, membership, other_membership, meeting):
        """Saving notes never touches another member's note on the same meeting."""
        MeetingNote.objects.save_for(meeting, user, ADMIN_NOTE)
        client.force_login(other_user)
        client.post(_note_url(meeting), {"body": ""})
        client.post(_note_url(meeting), {"body": MEMBER_NOTE})
        assert MeetingNote.objects.body_for(meeting, user) == ADMIN_NOTE

    def test_from_history_is_kept_on_redirect(self, client, other_user, other_membership, meeting):
        """Coming from Meeting History, the save returns to the same back link."""
        client.force_login(other_user)
        response = client.post(_note_url(meeting), {"body": "x", "from": "history"})
        assert response.url == _detail_url(meeting) + "?from=history#my-notes"

    def test_unknown_from_is_dropped(self, client, other_user, other_membership, meeting):
        """Only known back-navigation keys are carried into the redirect."""
        client.force_login(other_user)
        response = client.post(_note_url(meeting), {"body": "x", "from": "https://evil.example"})
        assert response.url == _detail_url(meeting) + "#my-notes"


# ============================================================================
# Reading notes: only ever your own
# ============================================================================


class TestMeetingNotePrivacy:
    """Nobody but the author can read a note on the meeting page."""

    @pytest.fixture
    def both_notes(self, meeting, user, other_user, membership, other_membership):
        """The club admin and a regular member each have a note on the same meeting."""
        MeetingNote.objects.save_for(meeting, user, ADMIN_NOTE)
        MeetingNote.objects.save_for(meeting, other_user, MEMBER_NOTE)

    def test_member_sees_only_own_note(self, client, other_user, meeting, both_notes):
        """A regular member sees their own note and not the admin's."""
        client.force_login(other_user)
        content = client.get(_detail_url(meeting)).content.decode()
        assert MEMBER_NOTE in content
        assert ADMIN_NOTE not in content

    def test_club_admin_cannot_see_member_note(self, client, user, meeting, both_notes):
        """The club admin sees their own note and not the member's."""
        client.force_login(user)
        content = client.get(_detail_url(meeting)).content.decode()
        assert ADMIN_NOTE in content
        assert MEMBER_NOTE not in content

    def test_superuser_member_cannot_see_other_notes(self, client, user, meeting, both_notes):
        """Even a site superuser only sees their own note."""
        user.is_superuser = True
        user.is_staff = True
        user.save(update_fields=["is_superuser", "is_staff"])
        client.force_login(user)
        content = client.get(_detail_url(meeting)).content.decode()
        assert MEMBER_NOTE not in content

    def test_new_member_sees_empty_box(self, client, meeting, both_notes):
        """A member with no note sees an empty notes box, not anyone else's text."""
        newcomer = User.objects.create_user(username="newcomer", password="x")
        meeting.book_club.add_member(user=newcomer, added_by_user=meeting.in_charge_user)
        client.force_login(newcomer)
        content = client.get(_detail_url(meeting)).content.decode()
        assert "My Notes" in content
        assert ADMIN_NOTE not in content
        assert MEMBER_NOTE not in content
        assert "Last saved" not in content

    def test_non_member_cannot_open_meeting_page(self, client, meeting, both_notes):
        """Someone outside the club can't load the page at all."""
        outsider = User.objects.create_user(username="outsider", password="x")
        client.force_login(outsider)
        assert client.get(_detail_url(meeting)).status_code == HTTPStatus.NOT_FOUND

    def test_notes_not_in_django_admin(self, client, user, meeting, both_notes):
        """MeetingNote is deliberately not registered in the Django admin."""
        assert not admin.site.is_registered(MeetingNote)
        user.is_superuser = True
        user.is_staff = True
        user.save(update_fields=["is_superuser", "is_staff"])
        client.force_login(user)
        assert client.get("/admin/core/meetingnote/").status_code == HTTPStatus.NOT_FOUND
        meeting_admin = client.get(f"/admin/core/meeting/{meeting.pk}/change/").content.decode()
        assert MEMBER_NOTE not in meeting_admin
        assert ADMIN_NOTE not in meeting_admin

    def test_notes_not_shown_on_club_pages(self, client, user, other_user, meeting, upcoming_meeting, both_notes):
        """Club tabs and meeting history never show note text, even the viewer's own."""
        MeetingNote.objects.save_for(upcoming_meeting, other_user, MEMBER_NOTE)
        client.force_login(user)
        club_id = meeting.book_club_id
        for url in (
            reverse("book_club_detail", kwargs={"book_club_id": club_id}),
            reverse("meeting_list", kwargs={"book_club_id": club_id}),
        ):
            content = client.get(url).content.decode()
            assert MEMBER_NOTE not in content
            assert ADMIN_NOTE not in content


# ============================================================================
# Getting to your notes
# ============================================================================


class TestMeetingNoteLinks:
    """Members can reach their notes from meeting cards and meeting history."""

    def test_upcoming_card_links_to_notes_for_regular_member(
        self, client, other_user, other_membership, upcoming_meeting
    ):
        """Regular members (who don't see the manage gear) get a My notes link on upcoming meetings."""
        client.force_login(other_user)
        url = reverse("book_club_detail", kwargs={"book_club_id": upcoming_meeting.book_club_id})
        content = client.get(url).content.decode()
        assert f'href="{_detail_url(upcoming_meeting)}#my-notes"' in content
        assert "My notes" in content

    def test_history_links_to_notes(self, client, other_user, other_membership, meeting):
        """Each past meeting in Meeting History links to the member's notes."""
        client.force_login(other_user)
        content = client.get(reverse("meeting_list", kwargs={"book_club_id": meeting.book_club_id})).content.decode()
        assert f'href="{_detail_url(meeting)}?from=history#my-notes"' in content

    def test_back_link_returns_to_history(self, client, other_user, other_membership, meeting):
        """Opened from Meeting History, the back link goes back there."""
        client.force_login(other_user)
        content = client.get(_detail_url(meeting) + "?from=history").content.decode()
        assert reverse("meeting_list", kwargs={"book_club_id": meeting.book_club_id}) in content
        assert "Meeting History" in content

    def test_regular_member_has_no_edit_form(self, client, other_user, other_membership, meeting):
        """A regular member sees notes but not the manager-only edit form."""
        client.force_login(other_user)
        content = client.get(_detail_url(meeting)).content.decode()
        assert "My Notes" in content
        assert "Edit Meeting" not in content
