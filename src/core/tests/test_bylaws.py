"""Tests for freeform club bylaws (issue #191)."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import BYLAWS_MAX_LENGTH


def _config_url(book_club) -> str:
    return reverse("book_club_config", kwargs={"book_club_id": book_club.id})


def _overview_url(book_club) -> str:
    return reverse("book_club_detail", kwargs={"book_club_id": book_club.id})


@pytest.mark.django_db
class TestEditBylaws:
    """Admins write bylaws on the club settings page."""

    def test_admin_saves_bylaws(self, client, user, book_club):
        """Saving trims the text and turns Windows line endings into plain newlines."""
        client.force_login(user)
        response = client.post(
            _config_url(book_club),
            {"save_general": "1", "name": book_club.name, "bylaws": "  No spoilers.\r\n\r\nBring snacks.  "},
        )

        assert response.status_code == HTTPStatus.FOUND
        book_club.refresh_from_db()
        assert book_club.bylaws == "No spoilers.\n\nBring snacks."

    def test_admin_clears_bylaws(self, client, user, book_club):
        """Submitting an empty box removes the bylaws."""
        book_club.bylaws = "Old rules"
        book_club.save()
        client.force_login(user)

        response = client.post(_config_url(book_club), {"save_general": "1", "name": book_club.name, "bylaws": "   "})

        assert response.status_code == HTTPStatus.FOUND
        book_club.refresh_from_db()
        assert book_club.bylaws == ""

    def test_non_admin_cannot_change_bylaws(self, client, other_user, book_club, other_membership):
        """A regular member's POST is refused and the bylaws stay as they were."""
        book_club.bylaws = "Admin rules"
        book_club.save()
        client.force_login(other_user)

        client.post(_config_url(book_club), {"save_general": "1", "name": book_club.name, "bylaws": "Member rules"})

        book_club.refresh_from_db()
        assert book_club.bylaws == "Admin rules"

    def test_too_long_bylaws_are_rejected(self, client, user, book_club):
        """Text over the limit re-renders the form with an error and saves nothing."""
        client.force_login(user)

        response = client.post(
            _config_url(book_club),
            {"save_general": "1", "name": book_club.name, "bylaws": "x" * (BYLAWS_MAX_LENGTH + 1)},
        )

        assert response.status_code == HTTPStatus.OK
        assert "Bylaws cannot exceed" in response.content.decode()
        book_club.refresh_from_db()
        assert book_club.bylaws == ""

    def test_saving_bylaws_leaves_name_alone(self, client, user, book_club):
        """Saving the General tab with only new bylaws leaves the name as it was."""
        client.force_login(user)

        client.post(_config_url(book_club), {"save_general": "1", "name": book_club.name, "bylaws": "Rules"})

        book_club.refresh_from_db()
        assert book_club.name == "Test Book Club"
        assert book_club.bylaws == "Rules"

    def test_settings_page_prefills_saved_bylaws_for_admin(self, client, user, book_club):
        """The admin's bylaws box shows what is saved now."""
        book_club.bylaws = "Be kind"
        book_club.save()
        client.force_login(user)

        html = client.get(_config_url(book_club)).content.decode()

        assert 'id="bylaws-form"' in html
        assert 'name="bylaws"' in html
        assert "Be kind</textarea>" in html

    def test_settings_page_has_no_bylaws_form_for_members(self, client, other_user, book_club, other_membership):
        """Members read the bylaws on Overview; the settings page offers them no editor."""
        client.force_login(other_user)

        html = client.get(_config_url(book_club)).content.decode()

        assert 'id="bylaws-form"' not in html


@pytest.mark.django_db
class TestOverviewBylaws:
    """Members see the bylaws in the "How this club works" card at the bottom of Overview."""

    def test_member_sees_open_bylaws(self, client, other_user, book_club, other_membership):
        """Each paragraph renders on its own, shown open rather than folded away."""
        book_club.bylaws = "No spoilers.\n\nBring snacks."
        book_club.save()
        client.force_login(other_user)

        html = client.get(_overview_url(book_club)).content.decode()

        assert 'id="club-bylaws"' in html
        start = html.index('id="how-this-club-works"')
        assert "<details" not in html[start : html.index("</section>", start)]
        assert "<p>No spoilers.</p>" in html
        assert "<p>Bring snacks.</p>" in html

    def test_bylaws_sit_below_recent_activity(self, client, user, book_club, book):
        """The section is the last one on the tab, as the issue asks."""
        book_club.bylaws = "Rules"
        # A club with a book shows Recent Activity (a brand-new club shows a welcome card instead)
        book_club.current_book = book
        book_club.save()
        client.force_login(user)

        html = client.get(_overview_url(book_club)).content.decode()

        assert html.index("Recent Activity") < html.index('id="club-bylaws"')

    def test_bylaws_html_is_escaped(self, client, user, book_club):
        """Bylaws are plain text, so markup typed by an admin is shown, not run."""
        book_club.bylaws = "<script>alert(1)</script>"
        book_club.save()
        client.force_login(user)

        html = client.get(_overview_url(book_club)).content.decode()

        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html

    def test_no_section_without_bylaws(self, client, user, book_club):
        """A club with no bylaws shows no empty section."""
        client.force_login(user)

        html = client.get(_overview_url(book_club)).content.decode()

        assert 'id="club-bylaws"' not in html
