"""Club-cycle layouts retain role gates and resource links."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import BookClubRating
from core.tests.test_design_system import Elements


@pytest.mark.parametrize("role", ["member", "manager", "admin"])
def test_organize_exposes_only_permitted_actions(client, user, other_user, book_club, other_membership, role):
    """Member, manager and admin layouts match their existing capabilities."""
    if role == "manager":
        other_membership.make_manager(changed_by_user=user)
    elif role == "admin":
        other_membership.make_admin(changed_by_user=user)
    client.force_login(other_user)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    html = response.content.decode()
    elements = Elements(html)
    tabs = [item for item in elements.select("input") if item.get("name") == "book_club_tabs"]
    # Everyone sees the same four tabs; the current book and rotation live in club Settings.
    assert [item.get("value") for item in tabs] == ["overview", "books", "meetings", "members"]
    links = {item.get("href") for item in elements.select("a")}
    assert (reverse("poll_create", args=[book_club.id]) in links) == (role != "member")
    assert (reverse("meeting_create", args=[book_club.id]) in links) == (role != "member")
    # Settings lives in the club header for admins and managers; the Admin tab no longer repeats it.
    assert "Club Settings</a>" not in html
    assert (reverse("book_club_config", args=[book_club.id]) in links) == (role != "member")
    assert ("rotation_reset_modal" in html) is False


def test_current_book_controls_render_once_in_overview(client, user, book_club, book):
    """Moving the card must not duplicate patch targets or form controls."""
    book_club.current_book = book
    book_club.save(update_fields=["current_book"])
    client.force_login(user)
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    elements = Elements(html)
    for target in ["reading-status", "reading-progress"]:
        assert sum(item.get("id") == target for _, item in elements.tags) == 1
    overview = html.split('aria-label="Overview"', 1)[1].split('aria-label="Books"', 1)[0]
    assert reverse("current_book_progress", args=[book_club.id]) in overview
    assert reverse("rate_book", args=[book_club.id, book.id]) + "?view=overview" in overview
    assert book.title in overview
    assert 'type="range"' in overview
    assert "history.pushState" in html


def test_books_and_overview_keep_history_and_ranking(client, user, book_club, book):
    """Books lists the club's books (reading history folded in); Overview keeps ranking once the club has ratings."""
    book_club.current_book = book
    book_club.save(update_fields=["current_book"])
    # The ranking link only shows once someone in the club has rated a book (issue #651)
    BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=4)
    client.force_login(user)
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    books = html.split('aria-label="Books"', 1)[1].split('aria-label="Meetings"', 1)[0]
    overview = html.split('aria-label="Overview"', 1)[1].split('aria-label="Books"', 1)[0]
    book_links = {item.get("href") for item in Elements(books).select("a")}
    overview_links = {item.get("href") for item in Elements(overview).select("a")}
    assert reverse("book_detail", args=[book_club.id, book.id]) + "?from=books" in book_links
    assert reverse("book_club_books_list", args=[book_club.id]) not in book_links
    assert reverse("comparison", args=[book_club.id]) in overview_links
