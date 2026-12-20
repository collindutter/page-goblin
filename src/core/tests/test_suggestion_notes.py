"""Tests for suggestion notes: the club setting, saving a note, and showing it on the poll."""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import (
    SUGGESTION_NOTE_MAX_LENGTH,
    Book,
    BookClubConfiguration,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
)

if TYPE_CHECKING:
    from django.http import HttpResponse

NOTE = "Short, strange and wintry. A good one for January."


@pytest.fixture
def config(db, book_club):
    """The club's configuration, notes off (the default)."""
    config, _ = BookClubConfiguration.objects.get_or_create(book_club=book_club)
    return config


@pytest.fixture
def notes_on(config):
    """Turn suggestion notes on for the club."""
    config.allow_suggestion_notes = True
    config.save()
    return config


def _add_option(client, book_club, poll, **extra: str) -> HttpResponse:
    url = reverse("add_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
    data = {"title": "The Left Hand of Darkness", "author": "Ursula K. Le Guin", **extra}
    return client.post(url, data=data)


def _voting_poll_with_note(book_club, user, voting_type) -> BookClubPoll:
    poll = BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=voting_type,
        poll_opens_at=timezone.now() - timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Winter pick",
    )
    poll.status = BookClubPoll.Status.ACTIVE
    poll.save(update_fields=["status"])
    book = Book.objects.create(title="Piranesi", author="Susanna Clarke")
    BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=user, note=NOTE)
    other = Book.objects.create(title="Project Hail Mary", author="Andy Weir")
    BookClubPollOption.objects.create(poll=poll, book=other, option_index=2, added_by_user=user)
    return poll


class TestSetting:
    """The club setting itself."""

    def test_off_by_default(self, config):
        """New clubs don't show notes until an admin turns them on."""
        assert config.allow_suggestion_notes is False

    def test_admin_can_turn_on(self, client, user, book_club, config):
        """Saving the Voting & Polls form with the box ticked turns notes on."""
        client.force_login(user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        response = client.post(
            url,
            data={
                "save_voting_polls": "1",
                "voting_permission_type": "free",
                "poll_suggestor_type": "one_per_member",
                "suggestor_permission_type": "free",
                "allow_suggestion_notes": "on",
            },
        )
        assert response.status_code in (HTTPStatus.OK, HTTPStatus.FOUND)
        config.refresh_from_db()
        assert config.allow_suggestion_notes is True

    def test_unticking_turns_off(self, client, user, book_club, notes_on):
        """Saving the form without the box turns notes off."""
        client.force_login(user)
        url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        client.post(
            url,
            data={
                "save_voting_polls": "1",
                "voting_permission_type": "free",
                "poll_suggestor_type": "one_per_member",
                "suggestor_permission_type": "free",
            },
        )
        notes_on.refresh_from_db()
        assert notes_on.allow_suggestion_notes is False

    def test_settings_page_shows_checkbox(self, client, user, book_club, config):
        """Admins see the setting on the Voting & Polls tab."""
        client.force_login(user)
        response = client.get(reverse("book_club_config", kwargs={"book_club_id": book_club.id}))
        assert 'name="allow_suggestion_notes"' in response.content.decode()


class TestAddingANote:
    """Saving a note with a suggestion."""

    def test_note_saved_when_on(self, client, user, book_club, poll, notes_on):
        """With notes on, the note is saved on the poll option, trimmed."""
        client.force_login(user)
        _add_option(client, book_club, poll, note=f"  {NOTE}  ")
        option = poll.options.get(book__title="The Left Hand of Darkness")
        assert option.note == NOTE

    def test_note_ignored_when_off(self, client, user, book_club, poll, config):
        """With notes off, a note sneaked into the form is not saved."""
        client.force_login(user)
        _add_option(client, book_club, poll, note=NOTE)
        option = poll.options.get(book__title="The Left Hand of Darkness")
        assert option.note == ""

    def test_note_is_optional(self, client, user, book_club, poll, notes_on):
        """Members can still suggest a book without a note."""
        client.force_login(user)
        _add_option(client, book_club, poll)
        assert poll.options.filter(book__title="The Left Hand of Darkness", note="").exists()

    def test_note_too_long_rejected(self, client, user, book_club, poll, notes_on):
        """A note over the limit doesn't add the option."""
        client.force_login(user)
        _add_option(client, book_club, poll, note="x" * (SUGGESTION_NOTE_MAX_LENGTH + 1))
        assert not poll.options.filter(book__title="The Left Hand of Darkness").exists()

    def test_form_shows_note_field_only_when_on(self, client, user, book_club, poll, config):
        """The suggestion form only asks for a note while the setting is on."""
        client.force_login(user)
        url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        assert 'name="note"' not in client.get(url).content.decode()
        config.allow_suggestion_notes = True
        config.save()
        assert 'name="note"' in client.get(url).content.decode()


class TestEditingANote:
    """Changing a note from the suggestion's Edit form."""

    def _edit(self, client, book_club, poll, option, note) -> HttpResponse:
        url = reverse(
            "edit_poll_option", kwargs={"book_club_id": book_club.id, "poll_id": poll.id, "option_id": option.id}
        )
        return client.post(url, data={"title": option.book.title, "author": option.book.author, "note": note})

    def test_edit_updates_note_when_on(self, client, user, book_club, poll, poll_option, notes_on):
        """With notes on, editing a suggestion changes its note."""
        client.force_login(user)
        response = self._edit(client, book_club, poll, poll_option, NOTE)
        assert response.status_code == HTTPStatus.OK
        poll_option.refresh_from_db()
        assert poll_option.note == NOTE
        assert NOTE in response.content.decode()

    def test_edit_leaves_note_alone_when_off(self, client, user, book_club, poll, poll_option, config):
        """With notes off, a saved note is kept as is (so turning notes back on brings it back)."""
        poll_option.note = "Saved earlier"
        poll_option.save()
        client.force_login(user)
        self._edit(client, book_club, poll, poll_option, "")
        poll_option.refresh_from_db()
        assert poll_option.note == "Saved earlier"


class TestShowingNotes:
    """Voters see notes on the ballot only while the setting is on."""

    @pytest.mark.parametrize("voting_type", [BookClubPoll.VotingType.STANDARD, BookClubPoll.VotingType.RANKED_CHOICE])
    def test_ballot_shows_note_when_on(self, client, user, book_club, notes_on, voting_type):
        """Both ballot styles show the note under the book."""
        poll = _voting_poll_with_note(book_club, user, voting_type)
        client.force_login(user)
        content = client.get(reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})).content
        assert 'id="vote-form"' in content.decode()
        assert NOTE in content.decode()

    @pytest.mark.parametrize("voting_type", [BookClubPoll.VotingType.STANDARD, BookClubPoll.VotingType.RANKED_CHOICE])
    def test_ballot_hides_note_when_off(self, client, user, book_club, config, voting_type):
        """Turning the setting off hides saved notes from voters."""
        poll = _voting_poll_with_note(book_club, user, voting_type)
        client.force_login(user)
        response = client.get(reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id}))
        assert NOTE not in response.content.decode()

    def test_note_shown_after_voting(self, client, user, book_club, notes_on):
        """After voting, the member's ranked list still shows notes."""
        poll = _voting_poll_with_note(book_club, user, BookClubPoll.VotingType.STANDARD)
        option = poll.options.get(note=NOTE)
        BookClubPollVote.objects.create_vote(poll=poll, user=user, option_ranks={option.id: 1})
        client.force_login(user)
        response = client.get(reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": poll.id}))
        assert NOTE in response.content.decode()


class TestManagePollAddBookNote:
    """The admin Add Book form on the Manage poll page (issue #583)."""

    def _manage_html(self, client, book_club, poll) -> str:
        url = reverse("poll_manage", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
        response = client.get(url)
        assert response.status_code == HTTPStatus.OK
        html = response.content.decode()
        # Only look inside the Add Book form, not the Edit forms on existing options
        start = html.index('id="add-option-form"')
        return html[start : html.index("</form>", start)]

    def test_add_book_form_has_note_field_when_on(self, client, user, book_club, poll, notes_on):
        """With notes on, admins can write the note while adding the book."""
        client.force_login(user)
        form_html = self._manage_html(client, book_club, poll)
        assert 'name="note"' in form_html
        assert "Why this book? (optional)" in form_html

    def test_add_book_form_has_no_note_field_when_off(self, client, user, book_club, poll, config):
        """With notes off, the Add Book form stays as it was."""
        client.force_login(user)
        assert 'name="note"' not in self._manage_html(client, book_club, poll)

    def test_admin_add_saves_note(self, client, user, book_club, poll, notes_on):
        """The note typed on the Manage poll page is saved with the new option."""
        client.force_login(user)
        _add_option(client, book_club, poll, note=f"  {NOTE}  ")
        option = poll.options.get(book__title="The Left Hand of Darkness")
        assert option.note == NOTE
