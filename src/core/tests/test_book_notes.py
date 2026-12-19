"""Tests for members' private book notes.

Notes live on a club book (not a meeting) because members often finish a book before a meeting
is scheduled; meetings reach the note through their book. The core promise is privacy: a
member's notes are only ever shown to that member. No other member, club admin, site superuser,
Django admin page or MCP tool can read them.
"""

from http import HTTPStatus

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookNote, Meeting

User = get_user_model()

ADMIN_NOTE = "Admin private: I skipped chapter nine"
MEMBER_NOTE = "Member private: the ending made me cry"


def _book_url(book_club, book) -> str:
    return reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})


def _note_url(book_club, book) -> str:
    return reverse("book_note", kwargs={"book_club_id": book_club.id, "book_id": book.id})


def _meeting_url(meeting: Meeting) -> str:
    return reverse("meeting_detail", kwargs={"book_club_id": meeting.book_club_id, "meeting_id": meeting.id})


# ============================================================================
# Model and manager
# ============================================================================


class TestBookNoteManager:
    """Tests for BookNote.objects helpers."""

    def test_save_for_creates_then_updates_one_note(self, book_club, book, user, membership):
        """Saving twice keeps one note per member per club book and stores the latest text."""
        BookNote.objects.save_for(book_club, book, user, "first")
        BookNote.objects.save_for(book_club, book, user, "second")
        assert BookNote.objects.count() == 1
        assert BookNote.objects.note_for(book_club, book, user).body == "second"

    def test_save_for_blank_clears_note(self, book_club, book, user, membership):
        """Blank or whitespace-only text deletes the note."""
        BookNote.objects.save_for(book_club, book, user, "something")
        assert BookNote.objects.save_for(book_club, book, user, "   \n ") is None
        assert not BookNote.objects.exists()

    def test_save_for_keeps_line_breaks(self, book_club, book, user, membership):
        """Notes keep the member's own formatting, including line breaks."""
        BookNote.objects.save_for(book_club, book, user, "- one\n- two\n")
        assert BookNote.objects.note_for(book_club, book, user).body == "- one\n- two\n"

    def test_for_user_only_returns_own_notes(self, book_club, book, user, other_user, membership, other_membership):
        """for_user and note_for never return another member's note."""
        BookNote.objects.save_for(book_club, book, user, ADMIN_NOTE)
        BookNote.objects.save_for(book_club, book, other_user, MEMBER_NOTE)
        assert [n.body for n in BookNote.objects.for_user(other_user)] == [MEMBER_NOTE]
        assert BookNote.objects.note_for(book_club, book, other_user).body == MEMBER_NOTE
        assert BookNote.objects.note_for(book_club, book, user).body == ADMIN_NOTE

    def test_notes_are_per_book(self, book_club, book, second_book, user, membership):
        """A note on one book doesn't show up on another."""
        BookNote.objects.save_for(book_club, book, user, "first book")
        assert BookNote.objects.note_for(book_club, second_book, user) is None

    def test_notes_are_per_club(self, book_club, book, user, other_user, membership):
        """The same book read in two clubs has a separate note in each."""
        other_club = BookClub.objects.create_with_admin(name="Other Club", admin_user=other_user)
        other_club.add_member(user=user, added_by_user=other_user)
        BookNote.objects.save_for(book_club, book, user, "club one")
        BookNote.objects.save_for(other_club, book, user, "club two")
        assert BookNote.objects.note_for(book_club, book, user).body == "club one"
        assert BookNote.objects.note_for(other_club, book, user).body == "club two"

    def test_unique_per_member_club_and_book(self, book_club, book, user, membership):
        """The database rejects a second note row for the same member, club and book."""
        BookNote.objects.create(book_club=book_club, book=book, user=user, body="a")
        with pytest.raises(IntegrityError):
            BookNote.objects.create(book_club=book_club, book=book, user=user, body="b")

    def test_str_never_contains_note_text(self, book_club, book, user, membership):
        """The string form (used in logs and admin pickers) does not leak the note."""
        note = BookNote.objects.save_for(book_club, book, user, ADMIN_NOTE)
        assert ADMIN_NOTE not in str(note)

    def test_survives_meeting_cancel(self, book_club, book, user, membership, meeting):
        """Notes belong to the book, so cancelling a meeting keeps them."""
        BookNote.objects.save_for(book_club, book, user, "x")
        meeting.delete()
        assert BookNote.objects.exists()

    def test_deleted_with_user(self, book_club, book, other_user, other_membership):
        """Deleting an account removes that member's notes."""
        BookNote.objects.save_for(book_club, book, other_user, "x")
        other_user.delete()
        assert not BookNote.objects.exists()


# ============================================================================
# Saving notes
# ============================================================================


class TestBookNoteView:
    """Tests for book_note_view."""

    def test_unauthenticated_redirects_to_login(self, client, book_club, book):
        """Anonymous users are sent to log in and nothing is saved."""
        response = client.post(_note_url(book_club, book), {"body": "hi"})
        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url
        assert not BookNote.objects.exists()

    def test_get_not_allowed(self, client, user, membership, book_club, book):
        """The notes endpoint only accepts POST."""
        client.force_login(user)
        assert client.get(_note_url(book_club, book)).status_code == HTTPStatus.METHOD_NOT_ALLOWED

    def test_member_saves_notes_before_any_meeting(self, client, other_user, other_membership, book_club, book):
        """A regular member can write notes on a book that has no meeting yet."""
        assert not Meeting.objects.filter(book=book).exists()
        client.force_login(other_user)
        response = client.post(_note_url(book_club, book), {"body": MEMBER_NOTE})
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == _book_url(book_club, book) + "#my-notes"
        assert BookNote.objects.note_for(book_club, book, other_user).body == MEMBER_NOTE

    def test_edit_then_clear(self, client, other_user, other_membership, book_club, book):
        """Saving again replaces the text, and saving blank clears it."""
        client.force_login(other_user)
        client.post(_note_url(book_club, book), {"body": "first"})
        client.post(_note_url(book_club, book), {"body": "second"})
        assert BookNote.objects.note_for(book_club, book, other_user).body == "second"
        client.post(_note_url(book_club, book), {"body": ""})
        assert not BookNote.objects.exists()

    def test_too_long_is_rejected(self, client, other_user, other_membership, book_club, book):
        """Text over the limit is not saved and the existing note is kept."""
        client.force_login(other_user)
        client.post(_note_url(book_club, book), {"body": "keep me"})
        response = client.post(_note_url(book_club, book), {"body": "x" * (BookNote.MAX_LENGTH + 1)}, follow=True)
        assert BookNote.objects.note_for(book_club, book, other_user).body == "keep me"
        assert "weren&#x27;t saved" in response.content.decode()

    def test_non_member_cannot_save(self, client, other_user, book_club, book):
        """Someone outside the club gets a 404 and nothing is saved."""
        client.force_login(other_user)
        assert client.post(_note_url(book_club, book), {"body": "x"}).status_code == HTTPStatus.NOT_FOUND
        assert not BookNote.objects.exists()

    def test_unknown_book_is_404(self, client, user, membership, book_club):
        """A book id that doesn't exist is not found."""
        client.force_login(user)
        missing = Book(title="Missing")
        assert client.post(_note_url(book_club, missing), {"body": "x"}).status_code == HTTPStatus.NOT_FOUND

    def test_cannot_write_as_someone_else(
        self, client, user, other_user, membership, other_membership, book_club, book
    ):
        """Extra form fields naming another user are ignored; the note belongs to the poster."""
        client.force_login(other_user)
        client.post(_note_url(book_club, book), {"body": MEMBER_NOTE, "user": str(user.id), "user_id": str(user.id)})
        assert BookNote.objects.get().user == other_user

    def test_cannot_overwrite_someone_elses_note(
        self, client, user, other_user, membership, other_membership, book_club, book
    ):
        """Saving notes never touches another member's note on the same book."""
        BookNote.objects.save_for(book_club, book, user, ADMIN_NOTE)
        client.force_login(other_user)
        client.post(_note_url(book_club, book), {"body": ""})
        client.post(_note_url(book_club, book), {"body": MEMBER_NOTE})
        assert BookNote.objects.note_for(book_club, book, user).body == ADMIN_NOTE

    def test_from_is_kept_on_redirect(self, client, other_user, other_membership, book_club, book):
        """The back link the member came from is kept after saving."""
        client.force_login(other_user)
        response = client.post(_note_url(book_club, book), {"body": "x", "from": "meeting-history"})
        assert response.url == _book_url(book_club, book) + "?from=meeting-history#my-notes"

    def test_unknown_from_is_dropped(self, client, other_user, other_membership, book_club, book):
        """Only known back-navigation keys are carried into the redirect."""
        client.force_login(other_user)
        response = client.post(_note_url(book_club, book), {"body": "x", "from": "https://evil.example"})
        assert response.url == _book_url(book_club, book) + "#my-notes"


# ============================================================================
# Reading notes: only ever your own
# ============================================================================


class TestBookNotePrivacy:
    """Nobody but the author can read a note, on the book page or the meeting page."""

    @pytest.fixture
    def both_notes(self, book_club, book, user, other_user, membership, other_membership):
        """The club admin and a regular member each have a note on the same book."""
        BookNote.objects.save_for(book_club, book, user, ADMIN_NOTE)
        BookNote.objects.save_for(book_club, book, other_user, MEMBER_NOTE)

    def test_member_sees_only_own_note_on_book_page(self, client, other_user, book_club, book, both_notes):
        """A regular member sees their own note and not the admin's."""
        client.force_login(other_user)
        content = client.get(_book_url(book_club, book)).content.decode()
        assert MEMBER_NOTE in content
        assert ADMIN_NOTE not in content

    def test_club_admin_cannot_see_member_note_on_book_page(self, client, user, book_club, book, both_notes):
        """The club admin sees their own note and not the member's."""
        client.force_login(user)
        content = client.get(_book_url(book_club, book)).content.decode()
        assert ADMIN_NOTE in content
        assert MEMBER_NOTE not in content

    def test_meeting_page_shows_only_own_note(self, client, user, other_user, meeting, both_notes):
        """The meeting page shows the viewer's own note on the meeting's book, and nobody else's."""
        client.force_login(other_user)
        content = client.get(_meeting_url(meeting)).content.decode()
        assert MEMBER_NOTE in content
        assert ADMIN_NOTE not in content
        client.force_login(user)
        content = client.get(_meeting_url(meeting)).content.decode()
        assert ADMIN_NOTE in content
        assert MEMBER_NOTE not in content

    def test_superuser_cannot_see_other_notes(self, client, user, book_club, book, meeting, both_notes):
        """Even a site superuser only sees their own note."""
        user.is_superuser = True
        user.is_staff = True
        user.save(update_fields=["is_superuser", "is_staff"])
        client.force_login(user)
        for url in (_book_url(book_club, book), _meeting_url(meeting)):
            assert MEMBER_NOTE not in client.get(url).content.decode()

    def test_new_member_sees_empty_box(self, client, book_club, book, meeting, both_notes):
        """A member with no note sees an empty notes box, not anyone else's text."""
        newcomer = User.objects.create_user(username="newcomer", password="x")
        book_club.add_member(user=newcomer, added_by_user=meeting.in_charge_user)
        client.force_login(newcomer)
        for url in (_book_url(book_club, book), _meeting_url(meeting)):
            content = client.get(url).content.decode()
            assert "My Notes" in content
            assert ADMIN_NOTE not in content
            assert MEMBER_NOTE not in content
            assert "Last saved" not in content

    def test_note_in_another_club_is_not_shown(self, client, user, other_user, membership, book_club, book):
        """A note written in one club doesn't appear on the same book's page in another club."""
        other_club = BookClub.objects.create_with_admin(name="Other Club", admin_user=other_user)
        other_club.add_member(user=user, added_by_user=other_user)
        BookNote.objects.save_for(other_club, book, user, "other club note")
        client.force_login(user)
        assert "other club note" not in client.get(_book_url(book_club, book)).content.decode()

    def test_non_member_cannot_open_book_page(self, client, book_club, book, both_notes):
        """Someone outside the club can't load the book page at all."""
        outsider = User.objects.create_user(username="outsider", password="x")
        client.force_login(outsider)
        assert client.get(_book_url(book_club, book)).status_code == HTTPStatus.NOT_FOUND

    def test_notes_not_in_django_admin(self, client, user, book, meeting, both_notes):
        """BookNote is deliberately not registered in the Django admin."""
        assert not admin.site.is_registered(BookNote)
        user.is_superuser = True
        user.is_staff = True
        user.save(update_fields=["is_superuser", "is_staff"])
        client.force_login(user)
        assert client.get("/admin/core/booknote/").status_code == HTTPStatus.NOT_FOUND
        for url in (f"/admin/core/meeting/{meeting.pk}/change/", f"/admin/core/book/{book.pk}/change/"):
            content = client.get(url).content.decode()
            assert MEMBER_NOTE not in content
            assert ADMIN_NOTE not in content

    def test_notes_not_shown_on_club_pages(self, client, user, book_club, meeting, upcoming_meeting, both_notes):
        """Club tabs and meeting history never show note text, even the viewer's own."""
        client.force_login(user)
        for url in (
            reverse("book_club_detail", kwargs={"book_club_id": book_club.id}),
            reverse("meeting_list", kwargs={"book_club_id": book_club.id}),
        ):
            content = client.get(url).content.decode()
            assert MEMBER_NOTE not in content
            assert ADMIN_NOTE not in content


# ============================================================================
# Getting to your notes
# ============================================================================


class TestBookNoteLinks:
    """Members reach their notes through the meeting's book."""

    def test_upcoming_card_links_to_book_notes(self, client, other_user, other_membership, upcoming_meeting):
        """Each upcoming meeting card has a My notes link to the meeting's book."""
        client.force_login(other_user)
        club = upcoming_meeting.book_club
        content = client.get(reverse("book_club_detail", kwargs={"book_club_id": club.id})).content.decode()
        assert f'href="{_book_url(club, upcoming_meeting.book)}?from=meetings#my-notes"' in content

    def test_history_links_to_book_notes(self, client, other_user, other_membership, meeting):
        """Each past meeting in Meeting History links to the notes on its book."""
        client.force_login(other_user)
        club = meeting.book_club
        content = client.get(reverse("meeting_list", kwargs={"book_club_id": club.id})).content.decode()
        assert f'href="{_book_url(club, meeting.book)}?from=meeting-history#my-notes"' in content

    def test_meeting_page_links_to_book_notes(self, client, other_user, other_membership, meeting):
        """The meeting page offers Add notes (no note yet) linking to the book's notes."""
        client.force_login(other_user)
        content = client.get(_meeting_url(meeting)).content.decode()
        assert f'href="{_book_url(meeting.book_club, meeting.book)}?from=meetings#my-notes"' in content
        assert "Add notes" in content

    def test_meeting_page_says_edit_when_note_exists(self, client, other_user, other_membership, meeting):
        """With a note on the meeting's book, the meeting page shows it and offers Edit notes."""
        BookNote.objects.save_for(meeting.book_club, meeting.book, other_user, MEMBER_NOTE)
        client.force_login(other_user)
        content = client.get(_meeting_url(meeting)).content.decode()
        assert MEMBER_NOTE in content
        assert "Edit notes" in content

    def test_meeting_page_follows_meeting_book(self, client, other_user, other_membership, meeting, second_book):
        """If the meeting's book is changed, the meeting page shows the note on the new book."""
        BookNote.objects.save_for(meeting.book_club, meeting.book, other_user, "old book note")
        BookNote.objects.save_for(meeting.book_club, second_book, other_user, "new book note")
        meeting.book = second_book
        meeting.save(update_fields=["book"])
        client.force_login(other_user)
        content = client.get(_meeting_url(meeting)).content.decode()
        assert "new book note" in content
        assert "old book note" not in content

    def test_book_page_notes_box_for_regular_member(self, client, other_user, other_membership, book_club, book):
        """Regular members get the notes box on the book page."""
        client.force_login(other_user)
        content = client.get(_book_url(book_club, book)).content.decode()
        assert "My Notes" in content
        assert f'action="{_note_url(book_club, book)}"' in content


# ============================================================================
# Showing that you already have notes
# ============================================================================


class TestHasNotesMarker:
    """Meeting cards and book lists show when you already have notes on a book, and only to you."""

    @staticmethod
    def _notes_link(content: str) -> str:
        start = content.index('data-testid="meeting-notes-link"')
        return content[start : content.index("</a>", start)]

    @staticmethod
    def _club_page(client, club) -> str:
        return client.get(reverse("book_club_detail", kwargs={"book_club_id": club.id})).content.decode()

    def test_book_ids_with_notes(self, book_club, book, second_book, user, other_user, other_membership):
        """Only the member's own noted books in that club come back."""
        BookNote.objects.save_for(book_club, book, other_user, MEMBER_NOTE)
        BookNote.objects.save_for(book_club, second_book, user, ADMIN_NOTE)
        assert BookNote.objects.book_ids_with_notes(book_club, other_user) == {book.id}
        assert BookNote.objects.book_ids_with_notes(book_club, user) == {second_book.id}

    def test_upcoming_card_says_add_notes_without_a_note(self, client, other_user, other_membership, upcoming_meeting):
        """With no note yet, the meeting card's button reads Add notes."""
        client.force_login(other_user)
        link = self._notes_link(self._club_page(client, upcoming_meeting.book_club))
        assert "Add notes" in link
        assert "fa-note-sticky" not in link

    def test_upcoming_card_says_my_notes_with_a_note(self, client, other_user, other_membership, upcoming_meeting):
        """With a note on the meeting's book, the button reads My notes with a note icon."""
        BookNote.objects.save_for(upcoming_meeting.book_club, upcoming_meeting.book, other_user, MEMBER_NOTE)
        client.force_login(other_user)
        link = self._notes_link(self._club_page(client, upcoming_meeting.book_club))
        assert "My notes" in link
        assert "fa-note-sticky" in link

    def test_history_card_marks_notes(self, client, other_user, other_membership, meeting):
        """Meeting History shows My notes for a book with a note."""
        BookNote.objects.save_for(meeting.book_club, meeting.book, other_user, MEMBER_NOTE)
        client.force_login(other_user)
        content = client.get(reverse("meeting_list", kwargs={"book_club_id": meeting.book_club.id})).content.decode()
        link = self._notes_link(content)
        assert "My notes" in link
        assert "fa-note-sticky" in link

    def test_shelf_marks_noted_book(self, client, book_club, book, other_user, other_membership, user):
        """The All Books shelf shows a Your notes badge on a book you wrote notes on."""
        book_club.set_current_book(book, user)
        client.force_login(other_user)
        assert 'data-testid="has-notes"' not in self._club_page(client, book_club)
        BookNote.objects.save_for(book_club, book, other_user, MEMBER_NOTE)
        assert 'data-testid="has-notes"' in self._club_page(client, book_club)

    def test_reading_history_marks_noted_book(
        self, client, book_club, book, second_book, other_user, other_membership, user
    ):
        """The reading history list shows the badge on a finished book you wrote notes on."""
        book_club.set_current_book(book, user)
        book_club.set_current_book(second_book, user)
        book_club.current_book_history.filter(book=book).update(closed_at=timezone.now())
        BookNote.objects.save_for(book_club, book, other_user, MEMBER_NOTE)
        client.force_login(other_user)
        content = client.get(reverse("book_club_books_list", kwargs={"book_club_id": book_club.id})).content.decode()
        assert 'data-testid="has-notes"' in content

    def test_no_marker_from_someone_elses_note(
        self, client, book_club, user, other_user, other_membership, upcoming_meeting
    ):
        """Another member's note never marks the book for you, admins included."""
        book_club.set_current_book(upcoming_meeting.book, user)
        BookNote.objects.save_for(book_club, upcoming_meeting.book, other_user, MEMBER_NOTE)
        client.force_login(user)
        content = self._club_page(client, book_club)
        assert 'data-testid="has-notes"' not in content
        assert "Add notes" in self._notes_link(content)
