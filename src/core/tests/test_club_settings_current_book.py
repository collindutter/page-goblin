"""The current book and rotation live at the top of club Settings, not in an Admin tab."""

import json
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.urls import reverse

from core.tests.test_design_system import Elements

if TYPE_CHECKING:
    from django.http import HttpResponse


def _patch_current_book(client, book_club, book_id) -> HttpResponse:
    return client.patch(
        reverse("book_club_config", args=[book_club.id]),
        data=json.dumps({"current_book": book_id}),
        content_type="application/json",
        HTTP_DATASTAR_REQUEST="true",
    )


@pytest.mark.parametrize("role", ["member", "manager", "admin"])
def test_club_page_has_no_admin_tab(client, user, other_user, book_club, other_membership, role):
    """Everyone sees the same four tabs."""
    if role == "manager":
        other_membership.make_manager(changed_by_user=user)
    elif role == "admin":
        other_membership.make_admin(changed_by_user=user)
    client.force_login(other_user)
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    tabs = [item.get("value") for item in Elements(html).select("input") if item.get("name") == "book_club_tabs"]
    assert tabs == ["overview", "books", "meetings", "members"]
    assert "club-tab-admin" not in html


@pytest.mark.parametrize(("role", "shown"), [("member", False), ("manager", True), ("admin", True)])
def test_settings_shows_current_book_to_organizers_only(
    client, user, other_user, book_club, other_membership, poll_option, role, shown
):
    """Admins and managers pick the current book at the top of Settings; plain members don't see it."""
    if role == "manager":
        other_membership.make_manager(changed_by_user=user)
    elif role == "admin":
        other_membership.make_admin(changed_by_user=user)
    client.force_login(other_user)
    response = client.get(reverse("book_club_config", args=[book_club.id]))
    if not shown:
        # Plain members don't get Settings at all: they go to "How this club works" on the club page.
        assert response.status_code == HTTPStatus.FOUND
        assert "current-book" not in response.content.decode()
        return
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    assert any(item.get("id") == "current-book" for item in elements.select("div")) is shown
    assert any(item.get("id") == f"current-book-{poll_option.book.id}" for item in elements.select("option")) is shown


def test_current_book_section_comes_first_and_targets_settings(client, user, book_club, poll_option):
    """The section sits above the club's general settings form and saves to the Settings URL."""
    client.force_login(user)
    html = client.get(reverse("book_club_config", args=[book_club.id])).content.decode()
    assert html.index('id="current-book"') < html.index('id="general-form"')
    assert f"@patch('{reverse('book_club_config', args=[book_club.id])}'" in html


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_settings_patch_sets_and_clears_current_book(client, user, other_user, book_club, other_membership, book, role):
    """Admins and managers set and clear the current book from Settings, with feedback on the page."""
    if role == "manager":
        other_membership.make_manager(changed_by_user=user)
    else:
        other_membership.make_admin(changed_by_user=user)
    client.force_login(other_user)

    response = _patch_current_book(client, book_club, str(book.id))
    assert response.status_code == HTTPStatus.OK
    assert response.templates[0].name == "core/book_club_config.html"
    assert f"Current book set to &#x27;{book.title}&#x27;" in response.content.decode()
    book_club.refresh_from_db()
    assert book_club.current_book == book

    response = _patch_current_book(client, book_club, "")
    assert response.status_code == HTTPStatus.OK
    assert "Cleared current book" in response.content.decode()
    book_club.refresh_from_db()
    assert book_club.current_book is None


def test_settings_patch_refused_for_member(client, other_user, book_club, other_membership, book):
    """A plain member can't change the current book from Settings."""
    client.force_login(other_user)
    response = _patch_current_book(client, book_club, str(book.id))
    assert response.status_code == HTTPStatus.FORBIDDEN
    book_club.refresh_from_db()
    assert book_club.current_book is None


def test_club_page_patch_still_sets_current_book(client, user, book_club, book):
    """The club page keeps its PATCH for anything that still uses it."""
    client.force_login(user)
    response = client.patch(
        reverse("book_club_detail", args=[book_club.id]),
        data=json.dumps({"current_book": str(book.id)}),
        content_type="application/json",
    )
    assert response.status_code == HTTPStatus.OK
    book_club.refresh_from_db()
    assert book_club.current_book == book


def test_rotation_section_is_admin_only(client, user, other_user, book_club, other_membership, rotation):
    """Admins see Rotation in Settings; managers see the current book but not the rotation reset."""
    client.force_login(user)
    admin_html = client.get(reverse("book_club_config", args=[book_club.id])).content.decode()
    assert 'id="rotation"' in admin_html
    assert "rotation_reset_modal" in admin_html
    assert reverse("rotation_reset", args=[book_club.id]) in admin_html

    other_membership.make_manager(changed_by_user=user)
    client.force_login(other_user)
    manager_html = client.get(reverse("book_club_config", args=[book_club.id])).content.decode()
    assert 'id="current-book"' in manager_html
    assert 'id="rotation"' not in manager_html
    assert "rotation_reset_modal" not in manager_html


def test_rotation_reset_returns_to_settings(client, user, book_club, rotation):
    """Resetting the rotation lands back in Settings, where the button is."""
    client.force_login(user)
    response = client.post(reverse("rotation_reset", args=[book_club.id]))
    assert response.status_code == HTTPStatus.FOUND
    assert response.url == reverse("book_club_config", args=[book_club.id])


def test_set_current_book_link_points_to_settings(client, user, book_club, poll_option):
    """With no current book, Overview's 'Set current book' opens the section in Settings."""
    client.force_login(user)
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    hrefs = {item.get("href") for item in Elements(html).select("a")}
    assert reverse("book_club_config", args=[book_club.id]) + "#current-book" in hrefs
    assert reverse("book_club_detail", args=[book_club.id]) + "#admin" not in hrefs
