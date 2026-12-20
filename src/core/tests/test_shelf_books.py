"""The club's book shelf lists only books the club picked, not every poll suggestion."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubPoll, BookClubPollOption, BookClubPollVote, BookClubRating


def _closed_poll_won_by(book_club, user, winner, loser, *, closes_at=None) -> BookClubPoll:
    """Create a poll that `winner` won on one vote, then close it without finalizing it."""
    poll = BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=BookClubPoll.VotingType.RANKED_CHOICE,
        poll_opens_at=timezone.now() - timedelta(days=2),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Next read",
    )
    poll.status = BookClubPoll.Status.ACTIVE
    poll.save(update_fields=["status"])
    winning = BookClubPollOption.objects.create(poll=poll, book=winner, option_index=1, added_by_user=user)
    losing = BookClubPollOption.objects.create(poll=poll, book=loser, option_index=2, added_by_user=user)
    BookClubPollVote.objects.create_vote(poll, user, {winning.id: 1, losing.id: 2})
    poll.status = BookClubPoll.Status.CLOSED
    poll.poll_closes_at = closes_at or timezone.now() + timedelta(minutes=1)
    poll.save(update_fields=["status", "poll_closes_at"])
    return poll


def _rate(book_club, book, user, value=4.0) -> None:
    BookClubRating.objects.create_or_update_rating(
        book=book,
        book_club=book_club,
        user=user,
        rating_value=value,
        rating_scale=BookClubRating.RatingScale.FIVE_STAR,
    )


@pytest.mark.django_db
class TestGetShelfBooks:
    """BookClub.get_shelf_books."""

    def test_leaves_out_books_only_suggested_in_a_poll(self, book_club, poll_with_options, book, second_book):
        """Suggestions alone don't put a book on the shelf, though get_all_books still has them."""
        assert list(book_club.get_shelf_books()) == []
        assert set(book_club.get_all_books()) == {book, second_book}

    def test_includes_current_and_past_reads(self, book_club, user, poll_with_options, book, second_book):
        """Every book that has been the current book stays on the shelf, newest first."""
        third_book = Book.objects.create(title="Only Suggested", author="Nobody")
        BookClubPollOption.objects.create(poll=poll_with_options, book=third_book, option_index=3)
        book_club.set_current_book(book=book, set_by_user=user)
        book_club.set_current_book(book=second_book, set_by_user=user)

        assert list(book_club.get_shelf_books()) == [second_book, book]

    def test_includes_rated_books_but_not_progress_only_rows(self, book_club, user, book, second_book):
        """A real rating puts a book on the shelf; a row with no rating does not."""
        _rate(book_club, book, user)
        BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=user, reading_progress=40)

        assert list(book_club.get_shelf_books()) == [book]

    def test_includes_pending_poll_winner_first(self, book_club, user, book, second_book):
        """A closed poll's winner shows before it's finalized, at the front, and the loser doesn't."""
        third_book = Book.objects.create(title="Earlier Read", author="Someone")
        book_club.set_current_book(book=third_book, set_by_user=user)
        _closed_poll_won_by(book_club, user, winner=book, loser=second_book)

        assert list(book_club.get_shelf_books()) == [book, third_book]

    def test_finalized_winner_is_listed_once(self, book_club, user, book, second_book):
        """Once the winner becomes the current book it is listed once, and the loser stays off."""
        poll = _closed_poll_won_by(book_club, user, winner=book, loser=second_book)
        poll.set_winner_as_current_book(set_by_user=user)

        assert list(book_club.get_shelf_books()) == [book]

    def test_ignores_winner_of_poll_the_club_moved_on_from(self, book_club, user, book, second_book):
        """A poll that closed before a later current-book change doesn't bring its winner back."""
        third_book = Book.objects.create(title="Picked Instead", author="Someone")
        _closed_poll_won_by(book_club, user, winner=book, loser=second_book, closes_at=timezone.now())
        book_club.set_current_book(book=third_book, set_by_user=user)

        assert list(book_club.get_shelf_books()) == [third_book]

    def test_ignores_other_clubs(self, book_club, user, book, second_book):
        """Another club's reads and ratings don't show on this club's shelf."""
        other_club = BookClub.objects.create_with_admin(name="Other Club", admin_user=user)
        other_club.set_current_book(book=book, set_by_user=user)
        _rate(other_club, second_book, user)

        assert list(book_club.get_shelf_books()) == []


@pytest.mark.django_db
def test_club_page_shelf_uses_picked_books_only(client, user, book_club, poll_with_options, book, second_book):
    """The club page's shelf shows the current book and not the poll's other suggestion."""
    book_club.set_current_book(book=book, set_by_user=user)
    client.force_login(user)

    response = client.get(reverse("book_club_detail", args=[book_club.id]))

    assert list(response.context["all_books"]) == [book]
    shelf_links = response.content.decode().split('class="pg-book-shelf"', 1)[1].split("</ul>", 1)[0]
    assert reverse("book_detail", args=[book_club.id, book.id]) in shelf_links
    assert reverse("book_detail", args=[book_club.id, second_book.id]) not in shelf_links
