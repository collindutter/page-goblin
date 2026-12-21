"""A club with no books yet shows one welcome card instead of empty sections (issue #661)."""

import pytest
from django.urls import reverse


def _overview(client, book_club) -> str:
    html = client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()
    return html.split('aria-label="Overview"', 1)[1].split('aria-label="Books"', 1)[0]


@pytest.mark.django_db
class TestClubWelcomeCard:
    """New clubs get next steps, not empty Current Book, Action Items and Activity sections."""

    def test_admin_sees_next_steps(self, client, user, book_club):
        """An admin gets Set the first book, Start a poll and Invite members, with the join code."""
        client.force_login(user)
        overview = _overview(client, book_club)
        assert "data-club-welcome" in overview
        assert "Set the first book" in overview
        assert reverse("poll_create", args=[book_club.id]) in overview
        assert "Invite members" in overview
        assert book_club.shortcode in overview

    def test_empty_sections_are_hidden(self, client, user, book_club):
        """No Current Book heading, Action Items or Recent Activity while the club is new."""
        client.force_login(user)
        overview = _overview(client, book_club)
        assert 'id="current-book-heading"' not in overview
        assert 'id="action-items-heading"' not in overview
        assert "Recent Activity" not in overview

    def test_member_sees_a_note_and_bylaws(self, client, other_user, other_membership, book_club):
        """A member is told the admins haven't picked a book, and sees bylaws if there are some."""
        book_club.bylaws = "Be kind."
        book_club.save(update_fields=["bylaws"])
        client.force_login(other_user)
        overview = _overview(client, book_club)
        assert "The admins haven't picked a book yet" in overview
        assert "Set the first book" not in overview
        assert book_club.shortcode not in overview
        assert 'id="club-bylaws"' in overview
        # In a new club the bylaws are all there is to read, so they start open
        bylaws_tag = overview.split('<details id="club-bylaws"', 1)[1].split(">", 1)[0]
        assert "open" in bylaws_tag

    @pytest.mark.usefixtures("active_poll")
    def test_open_poll_still_shows_as_action_item(self, client, user, book_club):
        """Once there's something to do, like a poll, Action Items come back."""
        client.force_login(user)
        overview = _overview(client, book_club)
        assert "data-club-welcome" in overview
        assert 'id="action-items-heading"' in overview

    def test_club_with_a_book_has_no_welcome_card(self, client, user, book_club, book):
        """With a current book, Overview is back to normal."""
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        client.force_login(user)
        overview = _overview(client, book_club)
        assert "data-club-welcome" not in overview
        assert 'id="current-book-heading"' in overview
        assert "Recent Activity" in overview
