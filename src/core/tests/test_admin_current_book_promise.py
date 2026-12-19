"""Tests for the Django admin page for promises to finish the current book."""

from __future__ import annotations

import pytest
from django.urls import reverse

from core.models import Book, BookClub, BookClubRating, CurrentBookPromise, User

pytestmark = pytest.mark.django_db


@pytest.fixture
def superuser() -> User:
    """A superuser who can open the admin."""
    return User.objects.create_superuser(username="admin", email="admin@example.com", password="pw")


@pytest.fixture
def club_with_promises() -> tuple[BookClub, User, User]:
    """A club whose current book has two promises, one kept (rated) and one not."""
    owner = User.objects.create_user(username="owner", password="pw")
    club = BookClub.objects.create_with_admin(name="Promise Club", admin_user=owner)
    book = Book.objects.create(title="Middlemarch", author="George Eliot", url="https://example.com/middlemarch")
    club.set_current_book(book=book, set_by_user=owner)
    kept = User.objects.create_user(username="kept_it", password="pw")
    pending = User.objects.create_user(username="still_reading", password="pw")
    for user in (kept, pending):
        club.add_member(user=user, added_by_user=owner)
        club.promise_to_finish_current_book(user)
    BookClubRating.objects.create(book_club=club, book=book, rated_by_user=kept, rating=4)
    return club, kept, pending


def test_promise_changelist_shows_each_promise_and_whether_it_was_kept(client, superuser, club_with_promises):
    """The list shows every promise with when the member rated the book since, if they have."""
    _, kept, pending = club_with_promises
    client.force_login(superuser)

    response = client.get(reverse("admin:core_currentbookpromise_changelist"))

    assert response.status_code == 200
    content = response.content.decode()
    assert kept.username in content
    assert pending.username in content
    admin_page = response.context["cl"].model_admin
    rated = {row.user.username: admin_page.get_rated_at(row) for row in response.context["cl"].result_list}
    assert rated["kept_it"] is not None
    assert rated["still_reading"] is None
    late = {row.user.username: admin_page.get_late(row) for row in response.context["cl"].result_list}
    assert late == {"kept_it": False, "still_reading": None}


def test_promise_changelist_search_by_member(client, superuser, club_with_promises):
    """Admins can search promises by the member's username."""
    client.force_login(superuser)

    response = client.get(reverse("admin:core_currentbookpromise_changelist"), {"q": "still_reading"})

    assert [row.user.username for row in response.context["cl"].result_list] == ["still_reading"]


def test_promise_change_page_opens(client, superuser, club_with_promises):
    """A single promise opens in the admin."""
    _, kept, _ = club_with_promises
    promise = CurrentBookPromise.objects.get(user=kept)
    client.force_login(superuser)

    response = client.get(reverse("admin:core_currentbookpromise_change", args=[promise.pk]))

    assert response.status_code == 200


def test_vote_change_page_uses_promise_autocomplete(client, superuser):
    """The vote admin looks up promises with autocomplete instead of loading every promise."""
    client.force_login(superuser)

    response = client.get(reverse("admin:core_bookclubpollvote_add"))

    assert response.status_code == 200
    assert 'data-field-name="promise"' in response.content.decode()


def test_promise_changelist_marks_late_rating(client, superuser, club_with_promises):
    """A rating made after the club finished the book shows as late, with its time."""
    club, _, pending = club_with_promises
    rating = BookClubRating.objects.create(
        book_club=club, book=club.current_book, rated_by_user=pending, rating=3, is_historical=True
    )
    client.force_login(superuser)

    response = client.get(reverse("admin:core_currentbookpromise_changelist"))

    admin_page = response.context["cl"].model_admin
    row = next(row for row in response.context["cl"].result_list if row.user == pending)
    assert admin_page.get_late(row) is True
    assert admin_page.get_rated_at(row) == rating.created_at


def test_progress_only_row_is_not_rated_in_admin(client, superuser, club_with_promises):
    """Logging reading progress without a rating doesn't show as rated."""
    club, _, pending = club_with_promises
    BookClubRating.objects.create(book_club=club, book=club.current_book, rated_by_user=pending, reading_progress=40)
    client.force_login(superuser)

    response = client.get(reverse("admin:core_currentbookpromise_changelist"))

    admin_page = response.context["cl"].model_admin
    row = next(row for row in response.context["cl"].result_list if row.user == pending)
    assert admin_page.get_rated_at(row) is None
