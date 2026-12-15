"""Rendered regression contracts for compact club content polish."""

from http import HTTPStatus

from django.urls import reverse

from core.tests.test_design_system import Elements


def test_empty_club_has_full_width_shelf_and_permission_gated_actions(client, user, book_club):
    """Empty Books and Admin tabs share a clear state without removing add-book access."""
    client.force_login(user)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    assert any(
        "pg-shelf-empty" in str(item.get("class", "")).split()
        and "pg-content-empty" in str(item.get("class", "")).split()
        for item in elements.select("li")
    )
    add_url = reverse("book_add", args=[book_club.id])
    assert sum(item.get("href") == add_url for item in elements.select("a")) == 3
    assert any("pg-club-member-row" in str(item.get("class", "")).split() for item in elements.select("li"))


def test_member_empty_club_does_not_offer_organizer_actions(client, other_user, other_membership, book_club):
    """A regular member sees the shelf state, not management controls."""
    client.force_login(other_user)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    assert not any(item.get("href") == reverse("book_add", args=[book_club.id]) for item in elements.select("a"))
    assert not any(item.get("value") == "admin" for item in elements.select("input"))
    assert any("pg-shelf-empty" in str(item.get("class", "")).split() for item in elements.select("li"))


def test_book_selection_keeps_patch_contract_and_visible_reading_controls(client, user, book_club, book, poll_option):
    """The wrapping selector retains book IDs, while rating and progress remain visible."""
    book_club.current_book = book
    book_club.save(update_fields=["current_book"])
    client.force_login(user)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    assert any("pg-current-book-selection" in str(item.get("class", "")).split() for item in elements.select("div"))
    selected = next(item for item in elements.select("option") if item.get("id") == f"current-book-{book.id}")
    assert selected["value"] == str(book.id)
    assert "selected" in selected
    ids = {item.get("id") for item in elements.select("div")}
    assert {"reading-status", "reading-progress"} <= ids
    assert any(item.get("type") == "range" for item in elements.select("input"))


def test_empty_reading_history_uses_same_quiet_state(client, user, book_club):
    """History keeps its club/Books return link and the shared empty-state hierarchy."""
    client.force_login(user)
    response = client.get(reverse("book_club_books_list", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    assert any("pg-content-empty" in str(item.get("class", "")).split() for item in elements.select("div"))
    back_url = reverse("book_club_detail", args=[book_club.id]) + "#books"
    assert any(item.get("href") == back_url for item in elements.select("a"))
