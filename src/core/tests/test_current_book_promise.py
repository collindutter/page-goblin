"""Tests for promising to finish the current book to vote before rating it."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import dateformat, timezone

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
    BookClubRating,
    CurrentBookPromise,
)

User = get_user_model()

PROMISE_LABEL = "I promise to finish"
NOT_ELIGIBLE = "You are not eligible to vote in this book poll"


@pytest.fixture
def admin(db):
    """Admin of the club."""
    return User.objects.create_user(username="admin", email="admin@example.com", password="testpass123")


@pytest.fixture
def reader(db):
    """Member still reading the current book."""
    return User.objects.create_user(username="reader", email="reader@example.com", password="testpass123")


@pytest.fixture
def club(db, admin, reader):
    """Club with an admin and one member."""
    club = BookClub.objects.create_with_admin(name="Promise Club", admin_user=admin)
    club.add_member(user=reader, added_by_user=admin)
    return club


def make_book(title: str) -> Book:
    """Create a book."""
    return Book.objects.create(title=title, author="Author", url=f"https://example.com/{title.replace(' ', '-')}")


@pytest.fixture
def current_book(db, club, admin):
    """The club's current book, which the reader hasn't rated."""
    book = make_book("Current Read")
    club.set_current_book(book=book, set_by_user=admin)
    return book


def set_voting_rule(club: BookClub, permission_type: str, x: int | None = None, y: int | None = None) -> None:
    """Set the club's voting permission rule."""
    config = club.get_configuration()
    assert config is not None
    config.voting_permission_type = permission_type
    config.voting_permission_x = x
    config.voting_permission_y = y
    config.save()


def finish_past_book(club: BookClub, admin, title: str, rater=None) -> Book:
    """Make a book the current book, optionally rate it, then clear it so it joins the reading history."""
    book = make_book(title)
    club.set_current_book(book=book, set_by_user=admin)
    if rater is not None:
        BookClubRating.objects.create(book_club=club, book=book, rated_by_user=rater, rating=4)
    club.clear_current_book(cleared_by_user=admin)
    return book


@pytest.fixture
def poll(db, club, admin, current_book):
    """An open standard poll with two options."""
    poll = BookClubPoll.objects.create_poll(
        book_club=club,
        owned_by_user=admin,
        voting_type=BookClubPoll.VotingType.STANDARD,
        poll_opens_at=timezone.now() - timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=1),
        title="Next read",
    )
    poll.status = BookClubPoll.Status.ACTIVE
    poll.save()
    for index, title in enumerate(["Option A", "Option B"], start=1):
        BookClubPollOption.objects.create(poll=poll, book=make_book(title), option_index=index, added_by_user=admin)
    return poll


# ============================================================================
# Eligibility rules
# ============================================================================


@pytest.mark.django_db
class TestPromiseEligibility:
    """A promise stands in for the current book's rating, and for nothing else."""

    def test_rate_current_book_rule_blocks_until_promise(self, club, reader, current_book):
        """Under "rate the current book", a promise lets a member vote."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)

        assert club.can_user_vote(reader)[0] is False
        assert club.can_user_vote_with_promise(reader) is True

        club.promise_to_finish_current_book(reader)

        assert club.can_user_vote(reader) == (True, "")
        assert club.can_user_vote_with_promise(reader) is False

    def test_promise_only_covers_the_book_it_was_made_for(self, club, admin, reader, current_book):
        """A promise for an earlier current book doesn't carry over to the next one."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)
        club.clear_current_book(cleared_by_user=admin)

        next_book = make_book("Next Book")
        club.set_current_book(book=next_book, set_by_user=admin)

        assert club.has_promised_current_book(reader) is False
        assert club.can_user_vote(reader)[0] is False
        assert club.can_user_vote_with_promise(reader) is True

    def test_promise_counts_as_current_book_in_combined_rule(self, club, admin, reader):
        """Under "current book and X of Y", the promise counts as the current book in the tally."""
        finish_past_book(club, admin, "Past Book", rater=reader)
        club.set_current_book(book=make_book("Current Read"), set_by_user=admin)
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y, x=2, y=2)

        assert club.can_user_vote(reader)[0] is False
        assert club.can_user_vote_with_promise(reader) is True

        club.promise_to_finish_current_book(reader)

        assert club.can_user_vote(reader) == (True, "")

    def test_combined_rule_still_needs_older_ratings(self, club, admin, reader):
        """A promise doesn't make up for older books the member didn't rate."""
        finish_past_book(club, admin, "Unrated Past Book")
        club.set_current_book(book=make_book("Current Read"), set_by_user=admin)
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y, x=2, y=2)

        assert club.can_user_vote_with_promise(reader) is False

        club.promise_to_finish_current_book(reader)
        can_vote, reason = club.can_user_vote(reader)

        assert can_vote is False
        assert "You've rated 1" in reason

    def test_x_of_y_rule_ignores_promise(self, club, admin, reader, current_book):
        """The plain "X of Y" rule is unchanged: a promise never counts there."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_X_OF_Y, x=1, y=1)

        assert club.can_user_vote(reader)[0] is False
        assert club.can_user_vote_with_promise(reader) is False

        club.promise_to_finish_current_book(reader)

        assert club.can_user_vote(reader)[0] is False

    def test_bad_standing_still_blocks(self, club, reader, current_book):
        """A promise doesn't get around a bad-standing restriction."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        config = club.get_configuration()
        config.restrict_voting_bad_standing = True
        config.save()
        BookClubMembership.objects.filter(book_club=club, user=reader).update(status=BookClubMembership.Status.BAD)

        assert club.can_user_vote_with_promise(reader) is False

    def test_no_promise_offered_when_already_eligible(self, club, reader, current_book):
        """Members who rated the book, or clubs with free voting, never see the promise."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.FREE)
        assert club.can_user_vote_with_promise(reader) is False

        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        BookClubRating.objects.create(book_club=club, book=current_book, rated_by_user=reader, rating=4)
        assert club.can_user_vote_with_promise(reader) is False

    def test_promise_needs_a_current_book(self, club, reader):
        """There's nothing to promise when the club has no current book."""
        with pytest.raises(ValueError, match="no current book"):
            club.promise_to_finish_current_book(reader)

    def test_promising_twice_keeps_one_promise(self, club, reader, current_book):
        """Promising again doesn't create a second record."""
        first = club.promise_to_finish_current_book(reader)
        second = club.promise_to_finish_current_book(reader)

        assert first == second
        assert CurrentBookPromise.objects.filter(book_club=club, user=reader).count() == 1


# ============================================================================
# Poll page and voting
# ============================================================================


@pytest.mark.django_db
class TestPromiseOnPollPage:
    """The poll page offers the promise only to members it would let vote."""

    def detail(self, client, club, poll):
        """Load the poll page."""
        return client.get(reverse("poll_detail", kwargs={"book_club_id": club.id, "poll_id": poll.id}))

    def vote(self, client, club, poll, *, promise: bool):
        """Vote for the first option, with or without ticking the promise."""
        data = {"option": str(poll.options.order_by("option_index").first().id)}
        if promise:
            data["promise_to_finish"] = "on"
        return client.post(reverse("poll_vote", kwargs={"book_club_id": club.id, "poll_id": poll.id}), data=data)

    def test_page_offers_promise_instead_of_warning(self, client, club, reader, poll):
        """A member held back only by the current book sees the ballot and the promise box."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)

        content = self.detail(client, club, poll).content.decode()

        assert PROMISE_LABEL in content
        assert 'name="promise_to_finish"' in content
        assert "Still reading Current Read?" in content
        assert 'id="vote-form"' in content
        assert NOT_ELIGIBLE not in content

    def test_page_keeps_warning_when_promise_wouldnt_help(self, client, club, admin, reader, poll):
        """A member also short on older ratings sees the usual warning and no promise."""
        club.clear_current_book(cleared_by_user=admin)
        finish_past_book(club, admin, "Unrated Past Book")
        club.set_current_book(book=make_book("Current Read"), set_by_user=admin)
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y, x=2, y=2)
        client.force_login(reader)

        content = self.detail(client, club, poll).content.decode()

        assert NOT_ELIGIBLE in content
        assert PROMISE_LABEL not in content
        assert 'id="vote-form"' not in content

    def test_vote_without_ticking_promise_is_refused(self, client, club, reader, poll):
        """Posting a ballot without the promise records nothing."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)

        response = self.vote(client, club, poll, promise=False)

        assert response.status_code == HTTPStatus.FOUND
        assert not BookClubPollVote.objects.filter(poll=poll, user=reader).exists()
        assert not CurrentBookPromise.objects.filter(user=reader).exists()

    def test_vote_with_promise_records_vote_and_promise(self, client, club, reader, poll, current_book):
        """Ticking the promise records the vote and the promise."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)

        response = self.vote(client, club, poll, promise=True)

        assert response.status_code == HTTPStatus.FOUND
        assert BookClubPollVote.objects.filter(poll=poll, user=reader).exists()
        assert CurrentBookPromise.objects.filter(book_club=club, book=current_book, user=reader).exists()

    def test_promise_box_ignored_when_not_needed(self, client, club, reader, poll):
        """A ticked box from a member who can already vote saves no promise."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.FREE)
        client.force_login(reader)

        self.vote(client, club, poll, promise=True)

        assert BookClubPollVote.objects.filter(poll=poll, user=reader).exists()
        assert not CurrentBookPromise.objects.filter(user=reader).exists()

    def test_promise_box_cant_bypass_other_rules(self, client, club, admin, reader, poll):
        """Ticking the box doesn't let in a member blocked by another rule."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_X_OF_Y, x=1, y=1)
        client.force_login(reader)

        self.vote(client, club, poll, promise=True)

        assert not BookClubPollVote.objects.filter(poll=poll, user=reader).exists()
        assert not CurrentBookPromise.objects.filter(user=reader).exists()

    def test_change_vote_needs_no_second_promise(self, client, club, reader, poll):
        """After promising, the member can change their vote without the box."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)
        self.vote(client, club, poll, promise=True)

        edit = client.get(reverse("poll_vote_edit", kwargs={"book_club_id": club.id, "poll_id": poll.id}))
        content = edit.content.decode()

        assert 'id="vote-form"' in content
        assert PROMISE_LABEL not in content


# ============================================================================
# Promised votes are visible to the club
# ============================================================================


@pytest.mark.django_db
class TestPromisedVotesShown:
    """Votes cast on a promise are marked and listed for every member."""

    def vote(self, client, club, poll, *, promise: bool):
        """Vote for the first option, with or without ticking the promise."""
        data = {"option": str(poll.options.order_by("option_index").first().id)}
        if promise:
            data["promise_to_finish"] = "on"
        return client.post(reverse("poll_vote", kwargs={"book_club_id": club.id, "poll_id": poll.id}), data=data)

    def detail(self, client, club, poll) -> str:
        """Load the poll page as the logged-in member."""
        url = reverse("poll_detail", kwargs={"book_club_id": club.id, "poll_id": poll.id})
        return client.get(url).content.decode()

    def test_vote_on_promise_is_marked(self, client, club, reader, poll, current_book):
        """The vote records the promise it rests on."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)

        self.vote(client, club, poll, promise=True)

        vote = BookClubPollVote.objects.get(poll=poll, user=reader)
        assert vote.promise is not None
        assert vote.promise.book == current_book

    def test_later_vote_on_same_promise_is_marked(self, club, admin, reader, poll):
        """A vote in another poll that still rests on the saved promise is marked too."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)
        option = poll.options.first()

        vote = BookClubPollVote.objects.create_vote(poll=poll, user=reader, option_ranks={option.id: 1})

        assert vote.promise is not None

    def test_vote_not_marked_when_promise_not_needed(self, club, reader, poll, current_book):
        """Once the member rates the book, a changed vote no longer rests on the promise."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)
        BookClubRating.objects.create(book_club=club, book=current_book, rated_by_user=reader, rating=4)
        option = poll.options.first()

        vote = BookClubPollVote.objects.create_vote(poll=poll, user=reader, option_ranks={option.id: 1})

        assert vote.promise is None

    def test_free_voting_vote_not_marked(self, club, reader, poll):
        """Votes in clubs without the rule are never marked, even with a stray promise."""
        club.promise_to_finish_current_book(reader)
        option = poll.options.first()

        vote = BookClubPollVote.objects.create_vote(poll=poll, user=reader, option_ranks={option.id: 1})

        assert vote.promise is None

    def test_promised_votes_track_whether_promise_was_kept(self, club, reader, poll, current_book):
        """The list says whether each member has rated the book since."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)
        BookClubPollVote.objects.create_vote(poll=poll, user=reader, option_ranks={poll.options.first().id: 1})

        assert [(p.user, p.book, p.kept) for p in poll.get_promised_votes()] == [(reader, current_book, False)]

        BookClubRating.objects.create(book_club=club, book=current_book, rated_by_user=reader, rating=4)

        assert [p.kept for p in poll.get_promised_votes()] == [True]

    def test_progress_only_row_is_not_a_kept_promise(self, club, reader, poll, current_book):
        """Logging reading progress without a rating doesn't count as keeping the promise."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)
        BookClubPollVote.objects.create_vote(poll=poll, user=reader, option_ranks={poll.options.first().id: 1})
        BookClubRating.objects.create(book_club=club, book=current_book, rated_by_user=reader, reading_progress=50)

        assert [p.kept for p in poll.get_promised_votes()] == [False]

    def test_other_members_see_who_voted_on_a_promise(self, client, club, admin, reader, poll):
        """Every member sees the promised voters, but not how they voted."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)
        self.vote(client, club, poll, promise=True)

        client.force_login(admin)
        content = self.detail(client, club, poll)

        assert "Voted on a promise" in content
        assert "Promised to finish Current Read" in content
        assert "Not rated yet" in content
        assert ">reader<" in content
        assert "Option A" not in content.split('id="promised-votes"')[1]

    def test_no_section_without_promised_votes(self, client, club, admin, reader, poll, current_book):
        """Polls where nobody voted on a promise don't show the section."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        BookClubRating.objects.create(book_club=club, book=current_book, rated_by_user=reader, rating=4)
        client.force_login(reader)
        self.vote(client, club, poll, promise=False)

        client.force_login(admin)

        assert "Voted on a promise" not in self.detail(client, club, poll)

    def test_closed_results_mark_promised_voters(self, client, club, admin, reader, poll, current_book):
        """In the closed poll's voter lists, a promised voter carries a Promised mark."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)
        self.vote(client, club, poll, promise=True)
        rating = BookClubRating.objects.create(book_club=club, book=current_book, rated_by_user=reader, rating=4)
        poll.status = BookClubPoll.Status.CLOSED
        poll.save()

        client.force_login(admin)
        content = self.detail(client, club, poll)

        assert 'title="Voted on a promise to finish the current book"' in content
        assert "voted on a promise</span>" in content
        assert f"Rated {dateformat.format(timezone.localtime(rating.created_at), 'M j')}" in content
        assert "Rated after the club finished the book" not in content

    def test_closed_results_say_promise_votes_right_under_winner(self, client, club, admin, reader, poll):
        """Closed results lead with the winner, then one line naming who voted on a promise, above the table."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)
        self.vote(client, club, poll, promise=True)
        poll.status = BookClubPoll.Status.CLOSED
        poll.save()

        client.force_login(admin)
        content = self.detail(client, club, poll)

        summary = content.index('id="promised-votes-summary"')
        assert content.index("pg-poll-winner") < summary < content.index("All Results")
        line = content[summary : content.index("</p>", summary)]
        assert "1 vote rested on a promise:" in line
        assert ">reader<" in line
        assert "hasn&#x27;t rated yet" in line or "hasn't rated yet" in line
        # The full list stays lower down, below the results
        assert content.count('id="promised-votes"') == 1
        assert content.index('id="promised-votes"') > content.index("All Results")
        assert "cast on a promise" not in content

    def test_summary_counts_every_promised_vote(self, client, club, admin, reader, poll, current_book):
        """With more than one vote on a promise, the line gives the count and each member's status."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        second = User.objects.create_user(username="second", email="second@example.com", password="testpass123")
        club.add_member(user=second, added_by_user=admin)
        for member in (reader, second):
            client.force_login(member)
            self.vote(client, club, poll, promise=True)
        BookClubRating.objects.create(book_club=club, book=current_book, rated_by_user=second, rating=4)
        poll.status = BookClubPoll.Status.CLOSED
        poll.save()

        client.force_login(admin)
        content = self.detail(client, club, poll)

        summary = content.index('id="promised-votes-summary"')
        line = content[summary : content.index("</p>", summary)]
        assert "2 votes rested on a promise:" in line
        # The kept promise shows the day it was rated, like the full list below the table
        assert "(rated " in line
        assert "(hasn't rated yet)" in line

    def test_open_poll_keeps_promise_list_below_ballot(self, client, club, admin, reader, poll):
        """While the poll is open, the list keeps its place at the bottom without the callout."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        client.force_login(reader)
        self.vote(client, club, poll, promise=True)

        client.force_login(admin)
        content = self.detail(client, club, poll)

        assert "Voted on a promise" in content
        assert "cast on a promise" not in content


@pytest.mark.django_db
class TestWhenPromiseWasKept:
    """The promise list shows when each promise was kept, and marks ratings made after the book closed."""

    def promised_vote(self, club, reader, poll):
        """Vote on a promise under the "rate the current book" rule."""
        set_voting_rule(club, BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)
        BookClubPollVote.objects.create_vote(poll=poll, user=reader, option_ranks={poll.options.first().id: 1})

    def test_records_when_rated(self, club, reader, poll, current_book):
        """A rating keeps the promise and records when it was given."""
        self.promised_vote(club, reader, poll)
        rating, _, _ = BookClubRating.objects.create_or_update_rating(
            current_book, club, reader, 4, BookClubRating.RatingScale.FIVE_STAR
        )

        [promised] = poll.get_promised_votes()

        assert promised.kept
        assert promised.rated_at == rating.rated_at
        assert not promised.late

    def test_not_rated_has_no_date(self, club, reader, poll, current_book):
        """An open promise has no rating time."""
        self.promised_vote(club, reader, poll)

        [promised] = poll.get_promised_votes()

        assert (promised.kept, promised.rated_at, promised.late) == (False, None, False)

    def test_late_rating_still_keeps_promise_and_is_marked(self, club, reader, poll, current_book):
        """A rating after the club finished the book keeps the promise, marked as late."""
        self.promised_vote(club, reader, poll)
        BookClubRating.objects.create_or_update_rating(
            current_book, club, reader, 3, BookClubRating.RatingScale.FIVE_STAR, is_historical=True
        )

        [promised] = poll.get_promised_votes()

        assert promised.kept
        assert promised.late

    def test_rating_from_before_rated_at_uses_created_at(self, club, reader, poll, current_book):
        """Ratings stored before rated_at existed fall back to when the row was made."""
        self.promised_vote(club, reader, poll)
        rating = BookClubRating.objects.create(
            book_club=club, book=current_book, rated_by_user=reader, rating=4, rated_at=None
        )

        [promised] = poll.get_promised_votes()

        assert promised.rated_at == rating.created_at

    def test_page_shows_date_and_late_mark(self, client, club, admin, reader, poll, current_book):
        """The poll page says when each promise was kept and explains the late mark once."""
        self.promised_vote(club, reader, poll)
        rating, _, _ = BookClubRating.objects.create_or_update_rating(
            current_book, club, reader, 3, BookClubRating.RatingScale.FIVE_STAR, is_historical=True
        )
        client.force_login(admin)

        content = client.get(reverse("poll_detail", kwargs={"book_club_id": club.id, "poll_id": poll.id})).content
        content = content.decode()

        assert f"Rated {dateformat.format(timezone.localtime(rating.rated_at), 'M j')}*" in content
        assert content.count("* Rated after the club finished the book") == 1
