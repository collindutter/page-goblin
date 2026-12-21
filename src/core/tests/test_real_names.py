"""Members show by their real name where they set one, username only as a fallback (issue #665)."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import BookClubRating, Meeting

User = get_user_model()


@pytest.mark.django_db
class TestDisplayName:
    """User.display_name is the full name, else the username."""

    def test_full_name(self, user):
        """A member with a name set shows by it."""
        assert user.display_name == "Test User"

    def test_username_fallback(self, db):
        """A member with no name set shows by username."""
        nameless = User.objects.create_user(username="quietreader", password="x")
        assert nameless.display_name == "quietreader"


@pytest.mark.django_db
class TestRealNamesOnPages:
    """Lines like "Led by" and the ratings list use real names."""

    def test_book_page_uses_real_names_once(self, client, user, other_user, other_membership, book_club, book):
        """All Ratings shows one name per member, and "Led by" uses the real name."""
        book_club.set_current_book(book, user)
        Meeting.objects.create(
            book_club=book_club, book=book, meeting_at="2026-01-01T18:00Z", in_charge_user=other_user
        )
        book_club.current_book_history.filter(book=book).update(closed_at="2026-01-02T00:00Z")
        BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=other_user, rating=4)
        client.force_login(user)
        html = client.get(reverse("book_detail", args=[book_club.id, book.id])).content.decode()
        ledger = html.split("pg-rating-ledger", 1)[1].split("</ul>", 1)[0]
        assert "Other User" in ledger
        assert "otheruser<" not in ledger
        assert ledger.count("Other User") == 1
        assert ">Other User</a>" in html.split("Led by", 1)[1]

    def test_sidebar_shows_own_real_name(self, client, user, book_club):
        """The account link in the menu shows the member's own name."""
        client.force_login(user)
        html = client.get(reverse("index")).content.decode()
        assert '<span class="pg-nav-name">Test User</span>' in html

    def test_profile_title_uses_real_name(self, client, user, other_user, other_membership, book_club):
        """A member's profile page is titled with their name."""
        client.force_login(user)
        html = client.get(reverse("public_profile", args=[other_user.username])).content.decode()
        assert "<title>Other User - Page Goblin</title>" in html
