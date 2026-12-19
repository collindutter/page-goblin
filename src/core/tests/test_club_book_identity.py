"""A club keeps one Book per book, however many times it is suggested or read.

Each way of adding a book to a poll used to create a fresh Book row, so a book the club had
read showed up twice in its book list once someone suggested it again, and a book suggested in
two polls was two books, each with half its suggestion history.
"""

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubPoll, BookClubPollOption
from core.poll_commands import PollBook, PollCommand

if TYPE_CHECKING:
    from django.http import HttpResponse


@pytest.fixture
def no_notifications(monkeypatch):
    """Keep poll notifications in the process."""
    monkeypatch.setattr("core.models.notify_book_club", Mock())
    monkeypatch.setattr("core.models.notify_user", Mock())
    monkeypatch.setattr("core.poll_management.notify_user", Mock())


def _new_poll(book_club, user, title) -> BookClubPoll:
    return BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() + timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title=title,
    )


def _suggest(client, poll, title, author, **extra: str) -> HttpResponse:
    url = reverse("add_poll_option", kwargs={"book_club_id": poll.book_club_id, "poll_id": poll.id})
    return client.post(url, data={"title": title, "author": author, **extra})


def _edit(client, option, title, author, url="") -> HttpResponse:
    path = reverse(
        "edit_poll_option",
        kwargs={"book_club_id": option.poll.book_club_id, "poll_id": option.poll_id, "option_id": option.id},
    )
    return client.post(path, data={"title": title, "author": author, "url": url})


def _club_titles(book_club) -> list[str]:
    return sorted(book.title for book in book_club.get_all_books())


class TestSuggestingABookTheClubHas:
    """Suggesting a book the club already has reuses its Book."""

    def test_book_the_club_read_is_listed_once(self, client, user, book_club, poll):
        """The reported bug: add Piranesi as the current book, then suggest it in a poll."""
        piranesi = Book.objects.create(title="Piranesi", author="Susanna Clarke")
        book_club.set_current_book(piranesi, user)
        client.force_login(user)

        _suggest(client, poll, "Piranesi", "Susanna Clarke")

        assert _club_titles(book_club) == ["Piranesi"]
        assert poll.options.get().book == piranesi

    def test_book_suggested_in_two_polls_keeps_both_in_its_history(self, client, user, book_club):
        """A book suggested again in a later poll has one history with both polls."""
        first = _new_poll(book_club, user, "December poll")
        second = _new_poll(book_club, user, "January poll")
        client.force_login(user)

        _suggest(client, first, "Klara and the Sun", "Kazuo Ishiguro")
        _suggest(client, second, "Klara and the Sun", "Kazuo Ishiguro")

        klara = Book.objects.get()
        assert first.options.get().book == second.options.get().book == klara
        history_polls = {entry["poll"] for entry in book_club.get_book_suggestion_history(klara)}
        assert history_polls == {first, second}

    def test_title_and_author_match_ignoring_case_and_spaces(self, client, user, book_club):
        """Typing the same book a little differently still finds it."""
        first = _new_poll(book_club, user, "First")
        second = _new_poll(book_club, user, "Second")
        client.force_login(user)

        _suggest(client, first, "Piranesi", "Susanna Clarke")
        _suggest(client, second, "  piranesi ", "SUSANNA CLARKE")

        assert Book.objects.count() == 1

    def test_same_title_by_another_author_is_another_book(self, client, user, book_club):
        """Matching needs the author too, since different books can share a title."""
        first = _new_poll(book_club, user, "First")
        second = _new_poll(book_club, user, "Second")
        client.force_login(user)

        _suggest(client, first, "Persuasion", "Jane Austen")
        _suggest(client, second, "Persuasion", "Someone Else")

        assert Book.objects.count() == 2

    def test_open_library_key_matches_a_differently_typed_title(self, client, user, book_club):
        """With an Open Library key, the key decides, even if the title was typed differently."""
        first = _new_poll(book_club, user, "First")
        second = _new_poll(book_club, user, "Second")
        client.force_login(user)

        _suggest(client, first, "Dune", "Frank Herbert", open_library_key="OL893415W")
        _suggest(client, second, "Dune (Dune Chronicles #1)", "Frank Herbert", open_library_key="OL893415W")

        assert Book.objects.count() == 1

    def test_missing_details_are_filled_in_and_existing_ones_kept(self, client, user, book_club):
        """A later suggestion with a cover fills it in, but doesn't replace the link already saved."""
        first = _new_poll(book_club, user, "First")
        second = _new_poll(book_club, user, "Second")
        client.force_login(user)

        _suggest(client, first, "Piranesi", "Susanna Clarke", url="https://example.com/first")
        _suggest(client, second, "Piranesi", "Susanna Clarke", url="https://example.com/second", cover_id="12345")

        book = Book.objects.get()
        assert book.cover_id == 12345
        assert book.url == "https://example.com/first"

    def test_book_from_another_club_is_not_reused(self, client, user, book_club, poll):
        """Each club has its own Book rows; another club's copy isn't shared."""
        other_club = BookClub.objects.create_with_admin(name="Other Club", admin_user=user)
        other_book = Book.objects.create(title="Piranesi", author="Susanna Clarke")
        other_club.set_current_book(other_book, user)
        client.force_login(user)

        _suggest(client, poll, "Piranesi", "Susanna Clarke")

        assert poll.options.get().book != other_book

    def test_same_book_twice_in_one_poll_is_refused(self, client, user, book_club, poll):
        """The poll gets one option per book, and the member is told why."""
        client.force_login(user)

        _suggest(client, poll, "Piranesi", "Susanna Clarke")
        response = _suggest(client, poll, "piranesi", "Susanna Clarke")

        assert poll.options.count() == 1
        assert "'Piranesi' is already in this book poll." in [str(m) for m in get_messages(response.wsgi_request)]


class TestEditingASuggestion:
    """Editing a suggestion never renames a Book the club uses elsewhere."""

    def test_changing_to_another_book_leaves_the_read_book_alone(self, client, user, book_club, poll):
        """Replacing a suggestion that shares the club's read book points it at a new book."""
        piranesi = Book.objects.create(title="Piranesi", author="Susanna Clarke")
        book_club.set_current_book(piranesi, user)
        client.force_login(user)
        _suggest(client, poll, "Piranesi", "Susanna Clarke")
        option = poll.options.get()

        response = _edit(client, option, "Dune", "Frank Herbert")

        assert response.status_code == HTTPStatus.OK
        piranesi.refresh_from_db()
        option.refresh_from_db()
        assert piranesi.title == "Piranesi"
        assert option.book.title == "Dune"
        assert book_club.current_book == piranesi

    def test_correcting_the_same_book_updates_it(self, client, user, book_club, poll):
        """Fixing the case of a title or adding a link edits the book itself."""
        client.force_login(user)
        _suggest(client, poll, "piranesi", "Susanna Clarke")
        option = poll.options.get()
        book_id = option.book_id

        _edit(client, option, "Piranesi", "Susanna Clarke", url="https://example.com/piranesi")

        option.refresh_from_db()
        assert option.book_id == book_id
        assert option.book.title == "Piranesi"
        assert option.book.url == "https://example.com/piranesi"

    def test_changing_to_a_book_already_in_the_poll_is_refused(self, client, user, book_club, poll):
        """Two options can't end up suggesting the same book."""
        client.force_login(user)
        _suggest(client, poll, "Piranesi", "Susanna Clarke")
        _suggest(client, poll, "Dune", "Frank Herbert")
        dune = poll.options.get(book__title="Dune")

        _edit(client, dune, "Piranesi", "Susanna Clarke")

        dune.refresh_from_db()
        assert dune.book.title == "Dune"


class TestOtherWaysOfAddingBooks:
    """Duplicated polls, polls made with books, and MCP suggestions use the club's Book too."""

    def test_duplicated_poll_points_at_the_same_books(self, user, book_club, poll_with_options):
        """A copy of a poll suggests the same Book rows, not copies of them."""
        copy = BookClubPoll.objects.duplicate_poll(
            source_poll=poll_with_options,
            owned_by_user=user,
            poll_opens_at=timezone.now() + timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=2),
        )

        original_books = set(poll_with_options.options.values_list("book_id", flat=True))
        assert set(copy.options.values_list("book_id", flat=True)) == original_books

    def test_poll_created_with_books_reuses_the_read_book(self, user, book_club):
        """create_with_books (used by the demo and seed data) matches the club's books."""
        piranesi = Book.objects.create(title="Piranesi", author="Susanna Clarke")
        book_club.set_current_book(piranesi, user)

        poll = BookClubPoll.objects.create_with_books(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_closes_at=timezone.now() + timedelta(days=1),
            books_data=[
                {"title": "Piranesi", "author": "Susanna Clarke"},
                {"title": "Dune", "author": "Frank Herbert"},
                {"title": "dune", "author": "Frank Herbert"},
            ],
        )

        assert list(poll.options.order_by("option_index").values_list("book__title", "option_index")) == [
            ("Piranesi", 1),
            ("Dune", 2),
        ]
        assert poll.options.get(option_index=1).book == piranesi

    def test_mcp_suggestion_reuses_the_read_book(self, user, book_club, poll, no_notifications):
        """Suggesting through MCP matches the club's books the same way as the web form."""
        piranesi = Book.objects.create(title="Piranesi", author="Susanna Clarke")
        book_club.set_current_book(piranesi, user)

        command = PollCommand(
            operation="add_option", poll_id=poll.pk, book=PollBook(title="Piranesi", author="Susanna Clarke")
        )
        BookClubPoll.objects.execute_agent_change(book_club, user, command)

        assert poll.options.get().book == piranesi
        assert _club_titles(book_club) == ["Piranesi"]

    def test_mcp_refuses_a_book_already_in_the_poll(self, user, book_club, poll, no_notifications):
        """MCP gets a clear error instead of a second option for the same book."""
        command = PollCommand(
            operation="add_option", poll_id=poll.pk, book=PollBook(title="Piranesi", author="Susanna Clarke")
        )
        BookClubPoll.objects.execute_agent_change(book_club, user, command)

        with pytest.raises(ValidationError, match="already in this book poll"):
            BookClubPoll.objects.execute_agent_change(book_club, user, command)
        assert BookClubPollOption.objects.filter(poll=poll).count() == 1

    def test_mcp_edit_to_another_book_leaves_the_read_book_alone(self, user, book_club, poll, no_notifications):
        """MCP edits point the suggestion at another book rather than renaming a shared one."""
        piranesi = Book.objects.create(title="Piranesi", author="Susanna Clarke")
        book_club.set_current_book(piranesi, user)
        add = PollCommand(
            operation="add_option", poll_id=poll.pk, book=PollBook(title="Piranesi", author="Susanna Clarke")
        )
        option_id = BookClubPoll.objects.execute_agent_change(book_club, user, add)["option_id"]

        edit = PollCommand(
            operation="edit_option",
            poll_id=poll.pk,
            option_id=option_id,
            book=PollBook(title="Dune", author="Frank Herbert"),
        )
        BookClubPoll.objects.execute_agent_change(book_club, user, edit)

        piranesi.refresh_from_db()
        assert piranesi.title == "Piranesi"
        assert poll.options.get().book.title == "Dune"
