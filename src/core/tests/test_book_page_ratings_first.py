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

    def test_more_section_holds_details_and_recommendations(self, client, user, book_club, book, meeting):
        """The page order is fixed (#663): ratings, then More with details and recommendations."""
        book_club.set_current_book(book, user)
        client.force_login(user)
        html = _book_html(client, book_club, book)
        more = html.index('id="book-more"')
        assert html.index("Member Ratings") < more
        assert more < html.index('data-testid="book-details"') < html.index('id="recommendations"')

    def test_note_sits_above_all_ratings_and_more(self, client, user, book_club, book):
        """Your private note comes right after your own rating, above All Ratings and More (Ethan, Dec 20)."""
        client.force_login(user)
        html = _book_html(client, book_club, book)
        notes = html.index('id="my-notes"')
        assert html.index("Member Ratings") < notes < html.index('id="book-more"')
        if "All Ratings" in html:
            assert notes < html.index("All Ratings")

    def test_details_stay_open_by_default(self, client, user, book_club, book, meeting):
        """Meetings and polls under More start shown (Ethan's call, Dec 19)."""
        client.force_login(user)
        html = _book_html(client, book_club, book)
        assert 'data-signals="{showDetails: true}"' in html

    def test_add_note_looks_like_a_button(self, client, user, book_club, book):
        """Writing a note is a call to action, so the closed line shows as a small button, not a text link."""
        client.force_login(user)
        html = _book_html(client, book_club, book)
        add = html.split("data-add-note", 1)[0].rsplit("<span", 1)[1]
        assert "pg-btn" in add
        assert "pg-btn-primary" in add
