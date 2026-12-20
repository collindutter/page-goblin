"""Suggestion notes through the agent poll tools (issue #582)."""

from typing import Any, cast
from unittest.mock import Mock

import pytest
from django.core.exceptions import ValidationError
from mcp import Client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from pydantic import ValidationError as CommandValidationError

from core.mcp_server import create_server
from core.models import SUGGESTION_NOTE_MAX_LENGTH, BookClubConfiguration, BookClubPoll, BookClubPollOption
from core.poll_commands import PollBook, PollCommand

NOTE = "Short, strange and wintry. A good one for January."


@pytest.fixture(autouse=True)
def quiet_notifications(monkeypatch):
    """Notifications cannot leave the process."""
    monkeypatch.setattr("core.models.notify_book_club", Mock())
    monkeypatch.setattr("core.models.notify_user", Mock())
    monkeypatch.setattr("core.poll_management.notify_user", Mock())


@pytest.fixture
def config(book_club):
    """The club's configuration, notes off (the default)."""
    config, _ = BookClubConfiguration.objects.get_or_create(book_club=book_club)
    return config


@pytest.fixture
def notes_on(config):
    """Turn suggestion notes on for the club."""
    config.allow_suggestion_notes = True
    config.save()
    return config


def _run(book_club, user, command: PollCommand) -> dict[str, object]:
    return BookClubPoll.objects.execute_agent_change(book_club, user, command)


def _add(book_club, user, poll, **book: str) -> BookClubPollOption:
    result = _run(
        book_club,
        user,
        PollCommand(
            operation="add_option",
            poll_id=poll.pk,
            book=PollBook(title="Piranesi", author="Susanna Clarke", **book),
        ),
    )
    return BookClubPollOption.objects.get(pk=result["option_id"])


def _edit(book_club, user, poll, option, **book: str) -> BookClubPollOption:
    _run(
        book_club,
        user,
        PollCommand(
            operation="edit_option",
            poll_id=poll.pk,
            option_id=option.pk,
            book=PollBook(title="Piranesi", author="Susanna Clarke", **book),
        ),
    )
    option.refresh_from_db()
    return option


class TestAddingWithANote:
    """The add_option operation."""

    def test_note_saved_when_notes_on(self, book_club, user, poll, notes_on):
        """A note sent with the book is saved with the option."""
        assert _add(book_club, user, poll, note=f"  {NOTE}  ").note == NOTE

    def test_note_refused_when_notes_off(self, book_club, user, poll, config):
        """An agent hears why instead of the note vanishing."""
        with pytest.raises(ValidationError, match="doesn't allow suggestion notes"):
            _add(book_club, user, poll, note=NOTE)
        assert not poll.options.exists()

    def test_no_note_still_works_when_off(self, book_club, user, poll, config):
        """Leaving the note out works whether or not the club allows notes."""
        assert _add(book_club, user, poll).note == ""

    def test_note_too_long_refused(self):
        """The command refuses a note over the limit."""
        with pytest.raises(CommandValidationError):
            PollBook(title="Piranesi", author="Susanna Clarke", note="x" * (SUGGESTION_NOTE_MAX_LENGTH + 1))

    def test_limit_matches_the_web_form(self):
        """The command's limit is written out by hand, so keep it in step with the model."""
        assert PollBook.model_fields["note"].metadata[0].max_length == SUGGESTION_NOTE_MAX_LENGTH


class TestEditingANote:
    """The edit_option operation."""

    def test_edit_changes_note(self, book_club, user, poll, notes_on):
        """Sending a new note replaces the old one."""
        option = _add(book_club, user, poll, note="Old note")
        assert _edit(book_club, user, poll, option, note=NOTE).note == NOTE

    def test_leaving_note_out_keeps_it(self, book_club, user, poll, notes_on):
        """Editing the book without a note keeps the saved note."""
        option = _add(book_club, user, poll, note=NOTE)
        assert _edit(book_club, user, poll, option, url="https://example.com/piranesi").note == NOTE

    def test_empty_note_clears_it(self, book_club, user, poll, notes_on):
        """An empty note removes the saved one."""
        option = _add(book_club, user, poll, note=NOTE)
        assert _edit(book_club, user, poll, option, note="").note == ""

    def test_note_refused_when_notes_off(self, book_club, user, poll, notes_on):
        """A new note is refused once the club turns notes off, and the old note stays."""
        option = _add(book_club, user, poll, note=NOTE)
        notes_on.allow_suggestion_notes = False
        notes_on.save()
        with pytest.raises(ValidationError, match="doesn't allow suggestion notes"):
            _edit(book_club, user, poll, option, note="New note")
        option.refresh_from_db()
        assert option.note == NOTE

    def test_edit_when_off_leaves_saved_note_alone(self, book_club, user, poll, notes_on):
        """Same as the web Edit form: turning notes off hides notes but keeps them."""
        option = _add(book_club, user, poll, note=NOTE)
        notes_on.allow_suggestion_notes = False
        notes_on.save()
        option = _edit(book_club, user, poll, option, url="https://example.com/piranesi")
        assert option.note == NOTE

    def test_member_edits_own_note(self, book_club, other_user, other_membership, poll, notes_on):
        """Members can change the note on their own suggestion."""
        notes_on.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
        notes_on.save()
        option = _add(book_club, other_user, poll, note="Old note")
        assert _edit(book_club, other_user, poll, option, note=NOTE).note == NOTE


class TestReadingNotes:
    """inspect_polls shows notes the way the ballot does."""

    def _option(self, book_club, user, poll) -> dict[str, Any]:
        polls = cast("list[dict[str, Any]]", BookClubPoll.objects.inspect_for_agent(book_club, user, poll.pk)["polls"])
        return polls[0]

    def test_note_shown_when_on(self, book_club, user, poll, notes_on):
        """Agents see the note and that the club allows notes."""
        _add(book_club, user, poll, note=NOTE)
        detail = self._option(book_club, user, poll)
        assert detail["suggestion_notes_allowed"] is True
        assert detail["options"][0]["note"] == NOTE

    def test_note_hidden_when_off(self, book_club, user, poll, notes_on):
        """With notes off, agents see no note, as voters don't."""
        _add(book_club, user, poll, note=NOTE)
        notes_on.allow_suggestion_notes = False
        notes_on.save()
        detail = self._option(book_club, user, poll)
        assert detail["suggestion_notes_allowed"] is False
        assert detail["options"][0]["note"] == ""


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_note_through_mcp_tool(user, book_club, poll, settings):
    """End to end: an MCP client adds a suggestion with a note."""
    settings.MCP_WRITES_ENABLED = True
    await BookClubConfiguration.objects.filter(book_club=book_club).aupdate(allow_suggestion_notes=True)
    token = AccessToken(
        token="test-access-token",
        subject=str(user.pk),
        client_id="test-client",
        scopes=["club:read", "club:write"],
        claims={"book_club_id": str(book_club.pk)},
    )
    command = {
        "operation": "add_option",
        "poll_id": str(poll.pk),
        "book": {"title": "Piranesi", "author": "Susanna Clarke", "note": NOTE},
    }
    with auth_context_var.set(AuthenticatedUser(token)):
        async with Client(create_server()) as client:
            result = await client.call_tool("manage_poll", {"command": command, "request_key": "note-add"})
    assert not result.is_error, result.content
    option = await BookClubPollOption.objects.aget(poll=poll)
    assert option.note == NOTE
