"""Tests for a book's history on its page: meetings, and every poll the club suggested it in."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubPoll, BookClubPollOption, Meeting, User


def _poll(book_club: BookClub, user: User, *, days_ago: int, status: str = BookClubPoll.Status.CLOSED) -> BookClubPoll:
    """Create a poll that closed (or closes) ``days_ago`` days ago with the given status."""
    poll = BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.STANDARD,
        poll_opens_at=timezone.now() - timedelta(days=days_ago + 2),
        poll_closes_at=timezone.now() - timedelta(days=days_ago),
        title="",
    )
    BookClubPoll.objects.filter(id=poll.id).update(status=status)
    poll.refresh_from_db()
    return poll


def _suggest(poll: BookClubPoll, book: Book, user: User, *, days_ago: int) -> BookClubPollOption:
    """Add ``book`` to ``poll`` as suggested by ``user`` ``days_ago`` days ago."""
    option = BookClubPollOption.objects.create(
        poll=poll, book=book, option_index=poll.options.count() + 1, added_by_user=user
    )
    BookClubPollOption.objects.filter(id=option.id).update(created_at=timezone.now() - timedelta(days=days_ago))
    option.refresh_from_db()
    return option


def _detail_url(book_club: BookClub, book: Book) -> str:
    return reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})


@pytest.fixture
def picked_book(book_club, book, second_book, user, other_user, other_membership):
    """A book suggested and passed over twice, then picked by a third poll."""
    first = _poll(book_club, user, days_ago=300)
    _suggest(first, book, other_user, days_ago=305)
    _suggest(first, second_book, user, days_ago=305)
    second = _poll(book_club, user, days_ago=200)
    _suggest(second, book, user, days_ago=205)
    winning = _poll(book_club, user, days_ago=100)
    _suggest(winning, book, other_user, days_ago=105)
    book_club.set_current_book(book, user, poll=winning)
    book_club.set_current_book(second_book, user)
    return {"book": book, "first": first, "second": second, "winning": winning}


class TestGetBookSuggestionHistory:
    """Tests for BookClub.get_book_suggestion_history()."""

    def test_empty_for_book_never_suggested(self, book_club, book):
        """A book that never appeared in a poll or as a pick has no history."""
        assert book_club.get_book_suggestion_history(book) == []

    def test_lists_every_poll_newest_first(self, book_club, picked_book):
        """Each poll the book was suggested in is listed, newest poll first."""
        history = book_club.get_book_suggestion_history(picked_book["book"])

        assert [entry["poll"] for entry in history] == [
            picked_book["winning"],
            picked_book["second"],
            picked_book["first"],
        ]

    def test_marks_only_the_winning_poll_as_picked(self, book_club, picked_book):
        """The poll that made it the club's book is picked; earlier polls are not."""
        history = book_club.get_book_suggestion_history(picked_book["book"])

        assert [entry["status"] for entry in history] == ["picked", "not_picked", "not_picked"]
        assert [entry["picked"] for entry in history] == [True, False, False]

    def test_records_who_suggested_it_and_when(self, book_club, picked_book, user, other_user):
        """Each entry carries the member who suggested the book and when they did."""
        history = book_club.get_book_suggestion_history(picked_book["book"])

        assert [entry["suggested_by"] for entry in history] == [other_user, user, other_user]
        oldest = history[-1]["suggested_at"]
        assert timezone.now() - timedelta(days=306) < oldest < timezone.now() - timedelta(days=304)

    def test_open_and_canceled_polls(self, book_club, book, user):
        """A poll still running shows as open and a canceled poll as canceled, not as passed over."""
        running = _poll(book_club, user, days_ago=-3, status=BookClubPoll.Status.ACTIVE)
        _suggest(running, book, user, days_ago=1)
        canceled = _poll(book_club, user, days_ago=50, status=BookClubPoll.Status.CANCELLED)
        _suggest(canceled, book, user, days_ago=55)

        history = book_club.get_book_suggestion_history(book)

        assert [(entry["poll"], entry["status"]) for entry in history] == [
            (running, "open"),
            (canceled, "canceled"),
        ]

    def test_includes_pick_made_without_a_poll(self, book_club, book, user, other_user, other_membership):
        """A book set directly (no poll) shows as a pick with its recorded suggester."""
        book_club.set_current_book(book, user, suggested_by_user=other_user)

        history = book_club.get_book_suggestion_history(book)

        assert len(history) == 1
        assert history[0]["poll"] is None
        assert history[0]["suggested_by"] == other_user
        assert history[0]["status"] == "picked"

    def test_ignores_other_clubs(self, book_club, book, user):
        """Suggestions in another club's polls are not part of this club's history."""
        other_club = BookClub.objects.create_with_admin(name="Other Club", admin_user=user)
        _suggest(_poll(other_club, user, days_ago=10), book, user, days_ago=12)

        assert book_club.get_book_suggestion_history(book) == []
        assert len(other_club.get_book_suggestion_history(book)) == 1


class TestBookPageHistory:
    """Tests for the history shown at the bottom of a book's page."""

    def test_shows_each_suggestion_with_who_and_when(self, client, book_club, picked_book, user, other_user):
        """Every poll the book was in is listed with who suggested it, the month, and whether it was picked."""
        client.force_login(user)
        response = client.get(_detail_url(book_club, picked_book["book"]))

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        assert content.count("Suggested by") == 3
        oldest_month = (timezone.now() - timedelta(days=305)).strftime("%b %Y")
        assert f"in {oldest_month}" in content
        assert content.count(">Not picked<") == 2
        assert content.count(">Picked<") == 1
        assert other_user.username in content

    def test_links_to_every_poll(self, client, book_club, picked_book, user):
        """Each listed poll links back to that poll, the earlier ones included."""
        client.force_login(user)
        content = client.get(_detail_url(book_club, picked_book["book"])).content.decode()

        for key in ("first", "second", "winning"):
            poll_url = reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": picked_book[key].id})
            assert poll_url in content

    def test_lists_and_links_every_meeting(self, client, book_club, book, user):
        """All of the book's meetings are listed, each linking to its meeting page."""
        meetings = [
            Meeting.objects.create(
                book_club=book_club,
                book=book,
                in_charge_user=user,
                meeting_at=timezone.now() - timedelta(days=days),
                meeting_location="Somewhere",
            )
            for days in (40, 10)
        ]
        client.force_login(user)
        content = client.get(_detail_url(book_club, book)).content.decode()

        for meeting in meetings:
            assert reverse("meeting_detail", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id}) in content

    def test_no_details_section_without_history(self, client, book_club, book, user):
        """A book with no meetings, reading periods or suggestions shows no details toggle."""
        client.force_login(user)
        content = client.get(_detail_url(book_club, book)).content.decode()

        assert "Show Details" not in content
        assert "Suggested In" not in content


class TestDetailsOpenByDefault:
    """A book's meetings, reading periods and suggestion history show without tapping Show Details."""

    def test_details_start_open(self, client, book_club, user, picked_book):
        """The details panel renders visible, with a Hide Details toggle."""
        client.force_login(user)
        content = client.get(_detail_url(book_club, picked_book["book"])).content.decode()

        assert 'data-signals="{showDetails: true}"' in content
        start = content.index('data-testid="book-details"')
        panel_tag = content[content.rindex("<div", 0, start) : content.index(">", start)]
        assert 'class="flex flex-col' in panel_tag
        assert " hidden " not in panel_tag
        assert ">Hide Details</span>" in content
        assert "Suggested In" in content
