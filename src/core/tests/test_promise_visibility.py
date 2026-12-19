"""Tests for showing promises to finish the current book on the Members tab and member profiles."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import Book, BookClub, BookClubRating, CurrentBookPromise

User = get_user_model()


def make_user(username: str):
    """Create a user."""
    return User.objects.create_user(username=username, email=f"{username}@example.com", password="testpass123")


def make_book(title: str) -> Book:
    """Create a book."""
    return Book.objects.create(title=title, author="Author", url=f"https://example.com/{title.replace(' ', '-')}")


@pytest.fixture
def admin(db):
    """Admin of the club."""
    return make_user("admin")


@pytest.fixture
def reader(db):
    """Member who promised to finish the current book and hasn't rated it."""
    return make_user("reader")


@pytest.fixture
def finisher(db):
    """Member who promised to finish the current book and has rated it."""
    return make_user("finisher")


@pytest.fixture
def club(db, admin, reader, finisher):
    """Club whose current book has a kept and an unkept promise."""
    club = BookClub.objects.create_with_admin(name="Promise Club", admin_user=admin)
    for member in (reader, finisher):
        club.add_member(user=member, added_by_user=admin)
    book = make_book("Current Read")
    club.set_current_book(book=book, set_by_user=admin)
    club.promise_to_finish_current_book(reader)
    club.promise_to_finish_current_book(finisher)
    BookClubRating.objects.create(book_club=club, book=book, rated_by_user=finisher, rating=4)
    return club


@pytest.mark.django_db
class TestPromiseLookups:
    """The queries behind the Members tab and profiles."""

    def test_current_book_promises_say_whether_kept(self, club, admin, reader, finisher):
        """Each promise on the current book maps to whether the member has rated it since."""
        assert CurrentBookPromise.objects.for_current_books(club) == {reader.id: False, finisher.id: True}

    def test_progress_only_row_is_not_kept(self, club, reader):
        """Logging reading progress without a rating doesn't keep the promise."""
        BookClubRating.objects.create(book_club=club, book=club.current_book, rated_by_user=reader, reading_progress=50)

        assert CurrentBookPromise.objects.for_current_books(club)[reader.id] is False

    def test_promises_on_older_books_leave_the_members_tab(self, club, admin, reader):
        """Once the club moves on to another book, the Members tab only shows promises on the new one."""
        club.set_current_book(book=make_book("Next Read"), set_by_user=admin)

        assert CurrentBookPromise.objects.for_current_books(club) == {}

    def test_profile_only_shows_promises_in_the_viewers_clubs(self, club, reader):
        """Someone outside the club can't see promises made in it."""
        outsider = make_user("outsider")

        assert list(CurrentBookPromise.objects.for_profile(reader, outsider)) == []
        assert [p.book.title for p in CurrentBookPromise.objects.for_profile(reader, reader)] == ["Current Read"]


@pytest.mark.django_db
class TestMembersTab:
    """The Members tab marks who promised to finish the current book."""

    def test_members_tab_marks_promises(self, client, club, admin):
        """Members who promised show a badge saying whether they've rated the book since."""
        client.force_login(admin)

        content = client.get(reverse("book_club_detail", kwargs={"book_club_id": club.id})).content.decode()

        assert 'title="Promised to finish Current Read, not rated yet"' in content
        assert 'title="Promised to finish Current Read and has rated it"' in content
        assert content.count("Promise kept") == 1

    def test_members_tab_without_promises_has_no_badge(self, client, admin):
        """A club where nobody promised shows no promise badges."""
        club = BookClub.objects.create_with_admin(name="Quiet Club", admin_user=admin)
        client.force_login(admin)

        content = client.get(reverse("book_club_detail", kwargs={"book_club_id": club.id})).content.decode()

        assert "Promise kept" not in content
        assert "Promised to finish" not in content


@pytest.mark.django_db
class TestProfile:
    """A member's profile lists their promises to fellow club members."""

    def profile(self, client, user) -> str:
        """Load a public profile."""
        return client.get(reverse("public_profile", kwargs={"username": user.username})).content.decode()

    def test_fellow_member_sees_promise_and_whether_kept(self, client, club, admin, reader):
        """Another member of the club sees the promise and that it isn't kept yet."""
        client.force_login(admin)

        content = self.profile(client, reader)

        assert "Reading promises" in content
        assert "Current Read" in content
        assert "Promise Club" in content
        assert "Not rated yet" in content

    def test_kept_promise_shows_rated(self, client, club, admin, finisher):
        """A promise followed by a rating shows as rated."""
        client.force_login(admin)

        content = self.profile(client, finisher)

        assert "Rated it" in content
        assert "Not rated yet" not in content

    def test_outsider_does_not_see_promises(self, client, club, reader):
        """Someone who isn't in the club sees no promises."""
        client.force_login(make_user("outsider"))

        assert "Reading promises" not in self.profile(client, reader)

    def test_signed_out_visitor_does_not_see_promises(self, client, club, reader):
        """The public profile shows no promises to signed-out visitors."""
        assert "Reading promises" not in self.profile(client, reader)

    def test_member_sees_their_own_promises(self, client, club, reader):
        """Members see their own promises on their profile."""
        client.force_login(reader)

        content = self.profile(client, reader)

        assert "Reading promises" in content
        assert "Books you promised to finish" in content
