"""A member's book recommendations on their public profile."""

import pytest
from django.urls import reverse

from core.models import BookClub, BookRecommendation, User

SECTION = "data-profile-recommendations"


def _profile(client, viewer: User | None, owner: User) -> str:
    if viewer is not None:
        client.force_login(viewer)
    return client.get(reverse("public_profile", args=[owner.username])).content.decode()


def _recommend(book_club: BookClub, source_book, user: User, title: str, reason: str = "") -> BookRecommendation:
    return BookRecommendation.objects.recommend(
        book_club=book_club,
        source_book=source_book,
        user=user,
        book_data={"title": title, "author": "Some Author"},
        reason=reason,
    )


@pytest.fixture
def read_book(book_club, book, second_book, user):
    """A book the club has finished reading."""
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    return book


@pytest.fixture
def other_club(db, user):
    """A second club that `user` is in and `other_user` isn't."""
    return BookClub.objects.create_with_admin(name="Other Club", admin_user=user)


@pytest.fixture
def stranger(db):
    """A signed-in user who shares no club with `user`."""
    return User.objects.create_user(username="stranger", email="stranger@example.com", password="testpass123")


class TestMadeBy:
    """BookRecommendation.objects.made_by()."""

    def test_only_that_members_and_only_given_clubs(
        self, book_club, read_book, other_club, book, user, other_user, other_membership
    ):
        """Returns the member's own recommendations, newest first, filtered to the clubs given."""
        first = _recommend(book_club, read_book, user, "First")
        second = _recommend(book_club, read_book, user, "Second")
        other_club.set_current_book(book, user)
        elsewhere = _recommend(other_club, book, user, "Elsewhere")
        _recommend(book_club, read_book, other_user, "Not mine")
        assert list(BookRecommendation.objects.made_by(user)) == [elsewhere, second, first]
        assert list(BookRecommendation.objects.made_by(user, {book_club.id})) == [second, first]


class TestProfileRecommendations:
    """Who sees which recommendations on a profile."""

    def test_owner_sees_all_of_theirs(self, client, book_club, read_book, other_club, book, user):
        """On your own profile you see every recommendation you've made, with the club book and club."""
        _recommend(book_club, read_book, user, "Piranesi", reason="Same dreamy mood")
        other_club.set_current_book(book, user)
        _recommend(other_club, book, user, "The Remains of the Day")
        content = _profile(client, user, user)
        assert SECTION in content
        assert "Piranesi" in content
        assert "Same dreamy mood" in content
        assert "The Remains of the Day" in content
        assert "Other Club" in content
        link = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": read_book.id})
        assert f"{link}#recommendations" in content

    def test_club_mate_sees_only_shared_clubs(
        self, client, book_club, read_book, other_club, book, user, other_user, other_membership
    ):
        """Another member sees recommendations from clubs they share, and not from the others."""
        _recommend(book_club, read_book, user, "Piranesi")
        other_club.set_current_book(book, user)
        _recommend(other_club, book, user, "Secret Club Pick")
        content = _profile(client, other_user, user)
        assert "Piranesi" in content
        assert "Secret Club Pick" not in content
        assert "Other Club" not in content

    def test_stranger_and_signed_out_see_none(self, client, book_club, read_book, user, stranger):
        """People who share no club, and visitors who aren't signed in, see no recommendations."""
        _recommend(book_club, read_book, user, "Piranesi")
        assert SECTION not in _profile(client, stranger, user)
        client.logout()
        assert "Piranesi" not in _profile(client, None, user)

    def test_no_section_without_recommendations(self, client, user):
        """A member with no recommendations gets no empty section."""
        assert SECTION not in _profile(client, user, user)
