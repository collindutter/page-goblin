"""Tests for promising to finish the current book to suggest books before rating it."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubRating,
    CurrentBookPromise,
)
from core.notifications import NotificationType

User = get_user_model()

PROMISE_LABEL = "I promise to finish"
CANNOT_SUGGEST = "You cannot suggest books for this book poll"
Rule = BookClubConfiguration.SuggesterPermissionType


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
    """Club with an admin and one member, where every member suggests one book."""
    club = BookClub.objects.create_with_admin(name="Promise Club", admin_user=admin)
    club.add_member(user=reader, added_by_user=admin)
    config = club.get_configuration()
    config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
    config.save()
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


def set_rule(club: BookClub, permission_type: str, x: int | None = None, y: int | None = None) -> None:
    """Set the club's suggesting permission rule."""
    config = club.get_configuration()
    assert config is not None
    config.suggestor_permission_type = permission_type
    config.suggestor_permission_x = x
    config.suggestor_permission_y = y
    config.save()


def finish_past_book(club: BookClub, admin, title: str, rater=None) -> Book:
    """Make a book current, optionally rate it, then clear it so it joins the reading history."""
    book = make_book(title)
    club.set_current_book(book=book, set_by_user=admin)
    if rater is not None:
        BookClubRating.objects.create(book_club=club, book=book, rated_by_user=rater, rating=4)
    club.clear_current_book(cleared_by_user=admin)
    return book


@pytest.fixture
def draft_poll(db, club, admin, current_book):
    """A poll still taking suggestions, with the current book already set."""
    return BookClubPoll.objects.create_poll(
        book_club=club,
        owned_by_user=admin,
        voting_type=BookClubPoll.VotingType.STANDARD,
        poll_opens_at=timezone.now() + timedelta(hours=1),
        poll_closes_at=timezone.now() + timedelta(days=3),
        title="Next Read",
    )


# ============================================================================
# Eligibility rules
# ============================================================================


@pytest.mark.django_db
class TestSuggestEligibilityWithPromise:
    """A promise stands in for a rating of the current book when suggesting, as it does for voting."""

    def test_rate_current_book_rule_blocks_until_promise(self, club, reader, current_book):
        """Under "rate the current book", a promise is what lets the member suggest."""
        set_rule(club, Rule.READ_LAST_BOOK)

        assert not club.can_user_suggest(reader)[0]
        assert club.can_user_suggest_with_promise(reader)

        club.promise_to_finish_current_book(reader)

        assert club.can_user_suggest(reader)[0]
        assert not club.can_user_suggest_with_promise(reader)

    def test_promise_made_to_vote_also_covers_suggesting(self, club, reader, current_book):
        """One promise to finish the book counts for both voting and suggesting."""
        set_rule(club, Rule.READ_LAST_BOOK)
        CurrentBookPromise.objects.create(book_club=club, book=current_book, user=reader)

        assert club.can_user_suggest(reader)[0]

    def test_promise_only_covers_the_book_it_was_made_for(self, club, admin, reader, current_book):
        """A promise lapses once the club moves on to another book."""
        set_rule(club, Rule.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)

        club.set_current_book(book=make_book("Next Read"), set_by_user=admin)

        assert not club.can_user_suggest(reader)[0]

    def test_promise_counts_as_current_book_in_combined_rule(self, club, admin, reader):
        """Under "current book and X of Y", the promise counts as the current book."""
        finish_past_book(club, admin, "Past Read", rater=reader)
        club.set_current_book(book=make_book("Current Read"), set_by_user=admin)
        set_rule(club, Rule.CURRENT_AND_X_OF_Y, x=2, y=2)

        assert not club.can_user_suggest(reader)[0]
        assert club.can_user_suggest_with_promise(reader)

    def test_combined_rule_still_needs_older_ratings(self, club, admin, reader):
        """The promise doesn't cover the older books the combined rule needs."""
        finish_past_book(club, admin, "Past Read", rater=None)
        club.set_current_book(book=make_book("Current Read"), set_by_user=admin)
        set_rule(club, Rule.CURRENT_AND_X_OF_Y, x=2, y=2)

        assert not club.can_user_suggest_with_promise(reader)

    def test_x_of_y_rule_ignores_promise(self, club, admin, reader, current_book):
        """Promises only stand in where the rule names the current book."""
        set_rule(club, Rule.READ_X_OF_Y, x=1, y=1)

        assert not club.can_user_suggest_with_promise(reader)

    def test_no_promise_offered_when_already_eligible(self, club, reader, current_book):
        """Members who can already suggest are never offered the promise."""
        set_rule(club, Rule.FREE)

        assert not club.can_user_suggest_with_promise(reader)

    def test_no_promise_without_current_book(self, club, reader):
        """With no current book there is nothing to promise."""
        set_rule(club, Rule.READ_LAST_BOOK)

        assert not club.can_user_suggest_with_promise(reader)


# ============================================================================
# Poll page and adding a suggestion
# ============================================================================


@pytest.mark.django_db
class TestSuggestOnPromise:
    """The poll page lets a member still reading suggest by promising, and saves the promise."""

    def detail(self, client, club, poll) -> str:
        """Load the poll page as the logged-in member."""
        return client.get(reverse("poll_detail", kwargs={"book_club_id": club.id, "poll_id": poll.id})).content.decode()

    def suggest(self, client, club, poll, *, promise: bool, title: str = "Suggested Book"):
        """Add a suggestion, with or without ticking the promise."""
        data = {"title": title, "author": "Someone", "url": "https://example.com/suggested"}
        if promise:
            data["promise_to_finish"] = "on"
        return client.post(reverse("add_poll_option", kwargs={"book_club_id": club.id, "poll_id": poll.id}), data=data)

    def test_page_offers_promise_instead_of_warning(self, client, club, reader, draft_poll):
        """A member still reading sees the form with the promise box, not the warning."""
        set_rule(club, Rule.READ_LAST_BOOK)
        client.force_login(reader)

        content = self.detail(client, club, draft_poll)

        assert "Still reading Current Read?" in content
        assert PROMISE_LABEL in content
        assert "Add Your Book Suggestion" in content
        assert CANNOT_SUGGEST not in content

    def test_page_without_rule_has_no_promise(self, client, club, reader, draft_poll):
        """Without a reading rule the form has no promise box."""
        set_rule(club, Rule.FREE)
        client.force_login(reader)

        content = self.detail(client, club, draft_poll)

        assert "Add Your Book Suggestion" in content
        assert PROMISE_LABEL not in content

    def test_page_keeps_warning_when_promise_wouldnt_help(self, client, club, reader, draft_poll):
        """When a promise wouldn't help, the warning stays."""
        set_rule(club, Rule.READ_X_OF_Y, x=1, y=1)
        client.force_login(reader)

        content = self.detail(client, club, draft_poll)

        assert CANNOT_SUGGEST in content
        assert PROMISE_LABEL not in content

    def test_suggesting_without_ticking_promise_is_refused(self, client, club, reader, draft_poll):
        """The suggestion is refused unless the box is ticked."""
        set_rule(club, Rule.READ_LAST_BOOK)
        client.force_login(reader)

        self.suggest(client, club, draft_poll, promise=False)

        assert not draft_poll.options.exists()
        assert not CurrentBookPromise.objects.filter(user=reader).exists()

    def test_suggesting_with_promise_saves_both(self, client, club, reader, draft_poll, current_book):
        """Ticking the box saves the suggestion and the promise."""
        set_rule(club, Rule.READ_LAST_BOOK)
        client.force_login(reader)

        self.suggest(client, club, draft_poll, promise=True)

        assert BookClubPollOption.objects.filter(poll=draft_poll, added_by_user=reader).count() == 1
        assert CurrentBookPromise.objects.filter(book_club=club, book=current_book, user=reader).exists()

    def test_promise_not_saved_when_suggestion_is_invalid(self, client, club, reader, draft_poll):
        """A suggestion that doesn't save leaves no promise behind."""
        set_rule(club, Rule.READ_LAST_BOOK)
        client.force_login(reader)

        client.post(
            reverse("add_poll_option", kwargs={"book_club_id": club.id, "poll_id": draft_poll.id}),
            data={"title": "", "promise_to_finish": "on"},
        )

        assert not CurrentBookPromise.objects.filter(user=reader).exists()

    def test_member_who_already_promised_needs_no_second_box(self, client, club, reader, draft_poll):
        """A member who already promised suggests without a second box."""
        set_rule(club, Rule.READ_LAST_BOOK)
        club.promise_to_finish_current_book(reader)
        client.force_login(reader)

        assert PROMISE_LABEL not in self.detail(client, club, draft_poll)
        self.suggest(client, club, draft_poll, promise=False)

        assert draft_poll.options.filter(added_by_user=reader).exists()

    def test_promise_box_cant_bypass_bad_standing(self, client, club, reader, draft_poll):
        """The box doesn't get round other rules, such as bad standing."""
        set_rule(club, Rule.READ_LAST_BOOK)
        config = club.get_configuration()
        config.restrict_suggesting_bad_standing = True
        config.save()
        membership = club.memberships.get(user=reader)
        membership.status = BookClubMembership.Status.BAD
        membership.save()
        client.force_login(reader)

        self.suggest(client, club, draft_poll, promise=True)

        assert not draft_poll.options.exists()
        assert not CurrentBookPromise.objects.filter(user=reader).exists()


# ============================================================================
# Who hears about suggesting
# ============================================================================


@pytest.mark.django_db
class TestMembersStillReadingAreIncluded:
    """Members who can suggest by promising stay in the draw and get the suggestion reminder."""

    def test_pick_x_draw_includes_member_still_reading(self, club, admin, reader, draft_poll):
        """The random draw of suggesters keeps members who can suggest by promising."""
        set_rule(club, Rule.READ_LAST_BOOK)
        BookClubRating.objects.create(book_club=club, book=club.current_book, rated_by_user=admin, rating=4)
        config = club.get_configuration()
        config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
        config.poll_suggestor_x = 2
        config.save()

        selected = draft_poll.select_random_suggesters(selected_by=admin)

        assert reader in selected

    def test_suggestion_reminder_reaches_member_still_reading(self, club, admin, reader, draft_poll):
        """The suggestion closing-soon reminder goes to members who can suggest by promising."""
        set_rule(club, Rule.READ_LAST_BOOK)
        BookClubRating.objects.create(book_club=club, book=club.current_book, rated_by_user=admin, rating=4)

        with patch("core.management.commands.process_reminders.notify_user", return_value=True) as mock_notify:
            call_command("process_reminders")

        reminded = [
            c[0][0] for c in mock_notify.call_args_list if c[0][1] == NotificationType.POLL_SUGGESTION_CLOSING_SOON
        ]
        assert reader in reminded
