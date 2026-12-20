"""The book page puts ratings before private notes and folds empty notes to one line (issue #652)."""

import pytest
from django.urls import reverse

from core.models import BookNote
from core.tests.test_design_system import Elements

HIDDEN_MESSAGE = "Ratings are hidden until the book closes or the meeting occurs"


def _book_html(client, book_club, book) -> str:
    url = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})
    return client.get(url).content.decode()


@pytest.mark.django_db
class TestBookPageRatingsFirst:
    """Ratings lead the page; notes come after and stay out of the way until wanted."""

    def test_ratings_come_before_notes(self, client, user, book_club, book):
        """Member Ratings is above My Notes in the page."""
        client.force_login(user)
        html = _book_html(client, book_club, book)
        assert html.index("Member Ratings") < html.index('id="my-notes"')

    def test_empty_note_folds_to_one_line(self, client, user, book_club, book):
        """With no note yet, notes are a closed "Add a private note" line that still holds the form."""
        client.force_login(user)
        html = _book_html(client, book_club, book)
        notes = [d for d in Elements(html).select("details") if d.get("id") == "my-notes"]
        assert len(notes) == 1
        assert "open" not in notes[0]
        assert "Add a private note" in html
        assert "data-add-note" in html
        assert 'name="body"' in html
        assert "Save notes" in html

    def test_saved_note_shows_open(self, client, user, book_club, book):
        """Once there's a note, the notes open with the text in the box."""
        BookNote.objects.save_for(book_club, book, user, "Bring up chapter nine")
        client.force_login(user)
        html = _book_html(client, book_club, book)
        notes = [d for d in Elements(html).select("details") if d.get("id") == "my-notes"]
        assert "open" in notes[0]
        assert "Bring up chapter nine" in html
        assert "data-add-note" not in html

    def test_hidden_ratings_said_once(self, client, user, book_club, book):
        """While ratings are hidden for the current book, the notice shows once, not twice."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        client.force_login(user)
        html = _book_html(client, book_club, book)
        assert html.count(HIDDEN_MESSAGE) == 1
        assert "All Ratings" not in html

    def test_notes_come_before_book_details(self, client, user, book_club, book, meeting):
        """Notes sit above the book's details (meetings, polls), so writing one stays the next step."""
        client.force_login(user)
        html = _book_html(client, book_club, book)
        assert 'data-testid="book-details"' in html
        assert html.index('id="my-notes"') < html.index('data-testid="book-details"')

    def test_add_note_looks_like_a_button(self, client, user, book_club, book):
        """Writing a note is a call to action, so the closed line shows as a small button, not a text link."""
        client.force_login(user)
        html = _book_html(client, book_club, book)
        add = html.split("data-add-note", 1)[0].rsplit("<span", 1)[1]
        assert "pg-btn" in add
