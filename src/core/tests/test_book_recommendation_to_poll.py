"""Tests for suggesting a recommended book in a poll, from the club book's page."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubConfiguration, BookClubPoll, BookClubPollOption, BookRecommendation

User = get_user_model()


@pytest.fixture
def read_book(book_club, book, second_book, user):
    """A book the club has finished reading."""
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    return book


@pytest.fixture
def recommendation(book_club, read_book, other_user, other_membership):
    """A member's recommendation for the read book, with Open Library details."""
    return BookRecommendation.objects.recommend(
        book_club=book_club,
        source_book=read_book,
        user=other_user,
        book_data={
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "url": "https://openlibrary.org/works/OL20893680W",
            "open_library_key": "OL20893680W",
            "cover_id": 10520611,
            "page_count": 272,
            "first_publish_year": 2020,
        },
        reason="Same dreamy mood",
    )


@pytest.fixture
def open_poll(book_club, user, book_club_config):
    """A poll still taking suggestions, where every member can add one book."""
    book_club_config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
    book_club_config.save()
    return BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() + timedelta(days=2),
        poll_closes_at=timezone.now() + timedelta(days=5),
        title="Spring pick",
    )


def _detail(client, member, book_club: BookClub, book: Book) -> str:
    client.force_login(member)
    url = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})
    return client.get(url).content.decode()


def _add_url(poll: BookClubPoll) -> str:
    return reverse("add_poll_option", kwargs={"book_club_id": poll.book_club_id, "poll_id": poll.id})


class TestAcceptingSuggestions:
    """BookClubPoll.objects.accepting_suggestions()."""

    def test_only_drafts_before_voting(self, book_club, user, open_poll):
        """Polls that opened, closed or were canceled are left out."""
        started = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() - timedelta(hours=1),
            poll_closes_at=timezone.now() + timedelta(days=1),
            title="Already voting",
        )
        canceled = BookClubPoll.objects.create_poll(
            book_club=book_club,
            owned_by_user=user,
            voting_type=BookClubPoll.VotingType.STANDARD,
            poll_opens_at=timezone.now() + timedelta(days=1),
            poll_closes_at=timezone.now() + timedelta(days=2),
            title="Canceled",
        )
        BookClubPoll.objects.filter(id=canceled.id).update(status=BookClubPoll.Status.CANCELLED)
        polls = list(BookClubPoll.objects.filter(book_club=book_club).accepting_suggestions())
        assert open_poll in polls
        assert started not in polls
        assert canceled.id not in {p.id for p in polls}


class TestSuggestButton:
    """The recommendation row offers Suggest in <poll> when the viewer can add to an open poll."""

    def test_button_shows_for_member_who_can_suggest(
        self, client, book_club, read_book, recommendation, open_poll, other_user
    ):
        """A member with a suggestion left sees a button that posts the book to the poll."""
        content = _detail(client, other_user, book_club, read_book)
        assert "Suggest in Spring pick" in content
        assert f'action="{_add_url(open_poll)}"' in content
        assert 'name="open_library_key" value="OL20893680W"' in content

    def test_no_button_without_an_open_poll(self, client, book_club, read_book, recommendation, other_user):
        """With no poll taking suggestions, there's no button."""
        content = _detail(client, other_user, book_club, read_book)
        assert "data-suggest-in-poll" not in content
        assert "Suggest in" not in content

    def test_no_button_when_member_used_their_suggestion(
        self, client, book_club, read_book, recommendation, open_poll, other_user
    ):
        """In a one-per-member poll, a member who already suggested a book sees no button."""
        taken = Book.objects.create(title="Something Else", author="Someone")
        BookClubPollOption.objects.create(poll=open_poll, book=taken, option_index=1, added_by_user=other_user)
        content = _detail(client, other_user, book_club, read_book)
        assert "data-suggest-in-poll" not in content

    def test_already_in_poll_links_to_it(
        self, client, book_club, read_book, recommendation, open_poll, user, other_user
    ):
        """If the book is already an option, the row links to the poll instead of offering it again."""
        same = Book.objects.create(title="  piranesi ", author="Susanna Clarke")
        BookClubPollOption.objects.create(poll=open_poll, book=same, option_index=1, added_by_user=user)
        content = _detail(client, other_user, book_club, read_book)
        assert "data-suggest-in-poll" not in content
        assert "In Spring pick" in content
        assert reverse("poll_detail", kwargs={"book_club_id": book_club.id, "poll_id": open_poll.id}) in content


class TestSuggestFromRecommendation:
    """Pressing the button adds the book to the poll through the normal suggestion rules."""

    def test_posting_adds_a_copy_of_the_book(self, client, book_club, recommendation, open_poll, other_user):
        """The poll gets its own Book row with the recommendation's details; the recommendation is untouched."""
        client.force_login(other_user)
        rec_book = recommendation.recommended_book
        response = client.post(
            _add_url(open_poll),
            data={
                "title": rec_book.title,
                "author": rec_book.author,
                "url": rec_book.url,
                "open_library_key": rec_book.open_library_key,
                "cover_id": rec_book.cover_id,
                "page_count": rec_book.page_count,
                "first_publish_year": rec_book.first_publish_year,
            },
        )
        assert response.status_code == HTTPStatus.FOUND
        option = open_poll.options.get()
        assert option.added_by_user == other_user
        assert option.book != rec_book
        assert option.book.title == "Piranesi"
        assert option.book.open_library_key == "OL20893680W"
        assert option.book.cover_id == rec_book.cover_id
        recommendation.refresh_from_db()
        assert recommendation.recommended_book == rec_book

    def test_removing_recommendation_keeps_poll_option(self, book_club, recommendation, open_poll, other_user):
        """Removing the recommendation later doesn't take the book out of the poll."""
        poll_book = Book.objects.create(title="Piranesi", author="Susanna Clarke")
        BookClubPollOption.objects.create(poll=open_poll, book=poll_book, option_index=1, added_by_user=other_user)
        recommendation.remove()
        assert open_poll.options.filter(book=poll_book).exists()

    def test_is_in_poll(self, recommendation, open_poll, user):
        """Matching ignores case and spaces but needs the same author."""
        assert recommendation.is_in_poll(open_poll) is False
        other = Book.objects.create(title="Piranesi", author="Someone Else")
        BookClubPollOption.objects.create(poll=open_poll, book=other, option_index=1, added_by_user=user)
        assert recommendation.is_in_poll(open_poll) is False
        match = Book.objects.create(title="PIRANESI", author=" susanna clarke")
        BookClubPollOption.objects.create(poll=open_poll, book=match, option_index=2, added_by_user=user)
        assert recommendation.is_in_poll(open_poll) is True


class TestQuietRecommendationControls:
    """Suggest is a small text link and the remove icon is quiet, not full buttons (issue #654)."""

    def test_suggest_is_a_text_link(self, client, book_club, read_book, recommendation, open_poll, other_user):
        """The suggest control is styled as a link, with no button chrome."""
        content = _detail(client, other_user, book_club, read_book)
        form = content.split("data-suggest-in-poll", 1)[1].split("</form>", 1)[0]
        submit = form.split('<button type="submit"', 1)[1].split(">", 1)[0]
        assert "pg-link" in submit
        assert "pg-btn" not in submit

    def test_remove_icon_has_no_button_chrome(self, client, book_club, read_book, recommendation, user):
        """The admin's remove control is a small icon with its label kept for screen readers."""
        content = _detail(client, user, book_club, read_book)
        remove = content.split('aria-label="Remove recommendation for', 1)[0].rsplit("<button", 1)[1]
        assert "pg-btn" not in remove
        assert "opacity-40" in remove
