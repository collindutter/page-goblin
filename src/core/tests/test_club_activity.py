"""Club activity shows what members care about, not an audit log."""

from datetime import timedelta

import pytest
from actstream import action
from actstream.models import Action
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.services.club_activity import club_actions, recent_member_activity

User = get_user_model()


def _member(book_club, username) -> User:
    person = User.objects.create_user(username=username, password="x", first_name=username.title())
    book_club.add_member(user=person, added_by_user=book_club.memberships.first().user)
    return person


def _log(actor, verb, book_club, target=None) -> None:
    action.send(actor, verb=verb, target=target, action_object=book_club)


def _overview(client, book_club) -> str:
    return client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()


def _activity_page(client, book_club) -> str:
    return client.get(reverse("activity_list", kwargs={"book_club_id": book_club.id})).content.decode()


@pytest.mark.django_db
class TestMergedMemberFeed:
    """The Overview feed keeps member moments and merges repeats of the same thing."""

    def test_ratings_of_one_book_merge_into_one_line(self, user, book_club, book):
        """Three ratings of one book read as one line, newest member first."""
        ana, ben = _member(book_club, "ana"), _member(book_club, "ben")
        Action.objects.all().delete()
        _log(user, "rated", book_club, book)
        _log(ben, "rated", book_club, book)
        _log(ana, "rated", book_club, book)

        (line,) = recent_member_activity(book_club, 5)

        assert line.verb == "rated"
        assert line.target == book
        assert line.actor == ana
        assert line.other_actors == [ben, user]
        assert line.others_count == 2

    def test_different_books_stay_separate_lines(self, user, book_club, book, second_book):
        """Rating two books is two lines, newest first."""
        Action.objects.all().delete()
        _log(user, "rated", book_club, book)
        _log(user, "rated", book_club, second_book)

        lines = recent_member_activity(book_club, 5)

        assert [line.target for line in lines] == [second_book, book]

    def test_admin_record_is_left_out(self, user, book_club, book, other_user, other_membership):
        """Role changes, canceled polls and rating edits stay out of the member feed."""
        Action.objects.all().delete()
        _log(user, "promoted to admin", book_club, other_user)
        _log(user, "canceled book poll", book_club)
        _log(user, "updated rating for", book_club, book)
        _log(user, "reset rotation", book_club)
        _log(user, "earned the First to Rate sticker for", book_club, book)
        _log(user, "set current book", book_club, book)

        verbs = [line.verb for line in recent_member_activity(book_club, 5)]

        assert verbs == ["set current book", "earned the First to Rate sticker for"]

    def test_limit_counts_lines_not_actions(self, user, book_club, book, second_book):
        """A merged line counts once toward the limit, and later repeats still join it."""
        ana = _member(book_club, "ana")
        Action.objects.all().delete()
        _log(ana, "rated", book_club, book)
        _log(user, "set current book", book_club, second_book)
        _log(user, "rated", book_club, book)

        lines = recent_member_activity(book_club, 2)

        assert [line.verb for line in lines] == ["rated", "set current book"]
        assert lines[0].other_actors == [ana]

    def test_full_log_keeps_everything(self, user, book_club, book):
        """The admin log is unfiltered and unmerged."""
        Action.objects.all().delete()
        _log(user, "rated", book_club, book)
        _log(user, "canceled book poll", book_club)

        assert club_actions(book_club, members_only=False).count() == 2
        assert club_actions(book_club, members_only=True).count() == 1


@pytest.mark.django_db
class TestOverviewActivity:
    """Members see merged member moments on Overview."""

    def test_overview_shows_merged_line_without_admin_rows(
        self, client, user, book_club, book, other_user, other_membership
    ):
        """'Ana and 2 others rated' shows; a promotion doesn't."""
        ana, ben = _member(book_club, "ana"), _member(book_club, "ben")
        Action.objects.all().delete()
        _log(user, "promoted to admin", book_club, ben)
        _log(user, "rated", book_club, book)
        _log(ben, "rated", book_club, book)
        _log(ana, "rated", book_club, book)
        client.force_login(other_user)

        html = _overview(client, book_club)

        assert "and 2 others" in html
        assert "promoted to admin" not in html

    def test_two_people_read_as_both_names(self, client, user, book_club, book, other_user, other_membership):
        """Two members of the same line are both named."""
        ana = _member(book_club, "ana")
        Action.objects.all().delete()
        _log(user, "rated", book_club, book)
        _log(ana, "rated", book_club, book)
        client.force_login(other_user)

        html = _overview(client, book_club)
        feed = html[html.index("Recent Activity") :]

        assert "Ana" in feed
        assert "Test" in feed
        assert "others" not in feed


@pytest.mark.django_db
class TestActivityPage:
    """See all shows admins the full log and members the member moments."""

    def test_admin_sees_full_log(self, client, user, book_club, other_user, other_membership):
        """Admins still see housekeeping rows."""
        Action.objects.all().delete()
        _log(user, "promoted to admin", book_club, other_user)
        client.force_login(user)

        assert "promoted to admin" in _activity_page(client, book_club)

    def test_member_sees_member_moments_only(self, client, user, book_club, book, other_user, other_membership):
        """Members don't get the admin record."""
        Action.objects.all().delete()
        _log(user, "promoted to admin", book_club, other_user)
        _log(user, "rated", book_club, book)
        client.force_login(other_user)

        html = _activity_page(client, book_club)

        assert "promoted to admin" not in html
        assert "rated" in html


@pytest.mark.django_db
class TestMeetingScheduledActivity:
    """Scheduling a meeting is a member moment in the feed."""

    def test_creating_a_meeting_logs_it(self, client, user, book_club, book):
        """The direct create form adds 'scheduled a meeting for <book>'."""
        book_club.set_current_book(book=book, set_by_user=user)
        Action.objects.all().delete()
        client.force_login(user)
        meeting_at = (timezone.localtime() + timedelta(days=7)).strftime("%Y-%m-%dT19:00")

        client.post(
            reverse("meeting_create", kwargs={"book_club_id": book_club.id}),
            {"book": str(book.id), "meeting_at": meeting_at, "meeting_location": "Library"},
        )

        logged = Action.objects.get()
        assert logged.verb == "scheduled a meeting for"
        assert logged.actor == user
        assert logged.target == book
        assert logged.action_object == book_club
