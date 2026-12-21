"""The Books tab holds the club's one list of books, with reading history folded in (issue #659)."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import BookClubRating


def _books_tab(client, book_club) -> str:
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    return html.split('aria-label="Books"', 1)[1].split('aria-label="Meetings"', 1)[0]


@pytest.fixture
def finished_book(book_club, book, second_book, user, other_user, other_membership):
    """`book` was read and closed; `second_book` is current. Both members rated `book`."""
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=user, rating=3.5)
    BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=other_user, rating=3)
    BookClubRating.objects.create(book_club=book_club, book=second_book, rated_by_user=other_user, rating=5)
    # Close the reading period after the ratings, so they count as made while the club read it
    book_club.current_book_history.filter(book=book).update(closed_at=timezone.now() + timedelta(minutes=1))
    return book


@pytest.mark.django_db
class TestBooksTabShelfList:
    """One list on the Books tab, as tappable rows, with labeled ratings."""

    def test_no_reading_history_button_or_view_book_buttons(self, client, user, finished_book, book_club):
        """The separate Reading History page and its View Book buttons are gone from the tab."""
        client.force_login(user)
        tab = _books_tab(client, book_club)
        assert "Reading History" not in tab
        assert f'href="{reverse("book_club_books_list", args=[book_club.id])}"' not in tab

    def test_finished_book_row_labels_ratings(self, client, user, finished_book, book_club):
        """A finished book's row reads "You 3.5 · Club 3.3" (no "/5" or "avg")."""
        client.force_login(user)
        tab = _books_tab(client, book_club)
        rows = tab.split('class="pg-book-rows"', 1)[1].split("</ul>", 1)[0]
        meta = rows.split('data-testid="shelf-row-meta">', 1)[1].split("</span>", 1)[0]
        assert meta.endswith("You 3.5 · Club 3.3")
        assert "/5" not in meta
        assert "avg" not in rows

    def test_current_book_row_shows_no_ratings(self, client, user, finished_book, second_book, book_club):
        """The current book is still being read, so its row has no ratings to spoil."""
        client.force_login(user)
        tab = _books_tab(client, book_club)
        rows = tab.split('class="pg-book-rows"', 1)[1].split("</ul>", 1)[0]
        current_row = rows.split(second_book.title, 1)[1].split("</li>", 1)[0]
        assert "Club 5" not in current_row
        assert "Current Book" in current_row

    def test_whole_row_links_to_book(self, client, user, finished_book, book_club):
        """Each row is one link to the book page, back to the Books tab."""
        client.force_login(user)
        tab = _books_tab(client, book_club)
        book_url = reverse("book_detail", args=[book_club.id, finished_book.id])
        assert f'href="{book_url}?from=books" class="pg-book-row-link"' in tab

    def test_list_and_covers_toggle(self, client, user, finished_book, book_club):
        """Rows show by default; a toggle switches to the covers grid."""
        client.force_login(user)
        tab = _books_tab(client, book_club)
        assert 'name="shelf_view" value="list" checked' in tab
        assert 'name="shelf_view" value="covers"' in tab
        assert 'class="pg-book-shelf"' in tab

    def test_back_link_from_old_history_param(self, client, user, finished_book, book_club):
        """Old ?from=history links on a book page go back to the club's Books tab."""
        client.force_login(user)
        url = reverse("book_detail", args=[book_club.id, finished_book.id]) + "?from=history"
        html = client.get(url).content.decode()
        assert f'href="{reverse("book_club_detail", args=[book_club.id])}#books"' in html
