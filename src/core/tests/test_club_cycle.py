"""Club-cycle layouts retain role gates and resource links."""

from http import HTTPStatus

import pytest
from django.urls import reverse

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
    assert ("admin" in {item.get("value") for item in tabs}) == (role != "member")
    links = {item.get("href") for item in elements.select("a")}
    assert (reverse("poll_create", args=[book_club.id]) in links) == (role != "member")
    assert (reverse("meeting_create", args=[book_club.id]) in links) == (role != "member")
    assert ("Club Settings</a>" in html) == (role == "admin")
    assert ("rotation_reset_modal" in html) is False


def test_current_book_controls_render_once_in_home(client, user, book_club, book):
    """Moving the card must not duplicate patch targets or form controls."""
    book_club.current_book = book
    book_club.save(update_fields=["current_book"])
    client.force_login(user)
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    elements = Elements(html)
    for target in ["reading-status", "reading-progress"]:
        assert sum(item.get("id") == target for _, item in elements.tags) == 1
    home = html.split('aria-label="This read"', 1)[1].split('aria-label="Choose next"', 1)[0]
    assert reverse("current_book_progress", args=[book_club.id]) in home
    assert reverse("current_book_rating", args=[book_club.id]) in home
    assert book.title in home
    assert 'type="range"' in home
    assert "history.pushState" in html


def test_shelf_retains_book_details_and_history(client, user, book_club, book):
    """The shelf keeps history and ranking routes beside the books."""
    book_club.current_book = book
    book_club.save(update_fields=["current_book"])
    client.force_login(user)
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    shelf = html.split('aria-label="Shelf"', 1)[1].split('aria-label="People"', 1)[0]
    links = {item.get("href") for item in Elements(shelf).select("a")}
    assert reverse("book_club_books_list", args=[book_club.id]) in links
    assert reverse("comparison", args=[book_club.id]) in links
