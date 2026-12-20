"""Bylaws on the read-only Settings page that regular members see (issue #586)."""

import pytest
from django.urls import reverse


def _settings_html(client, book_club) -> str:
    return client.get(reverse("book_club_config", kwargs={"book_club_id": book_club.id})).content.decode()


@pytest.mark.django_db
class TestReadOnlyBylaws:
    """Members who can't edit the settings can still read the bylaws there."""

    def test_member_sees_bylaws(self, client, other_user, book_club, other_membership):
        """Each paragraph shows, as on the Overview tab."""
        book_club.bylaws = "No spoilers.\n\nBring snacks."
        book_club.save()
        client.force_login(other_user)
        html = _settings_html(client, book_club)
        assert 'id="club-bylaws-readonly"' in html
        assert "<p>No spoilers.</p>" in html
        assert "<p>Bring snacks.</p>" in html
        assert 'id="bylaws-form"' not in html

    def test_member_sees_none_set(self, client, other_user, book_club, other_membership):
        """A club without bylaws says so, like the picture does."""
        client.force_login(other_user)
        html = _settings_html(client, book_club)
        assert "No bylaws set" in html
        assert 'id="club-bylaws-readonly"' not in html

    def test_bylaws_text_is_escaped(self, client, other_user, book_club, other_membership):
        """What an admin types shows as text, never as page markup."""
        book_club.bylaws = "<script>alert(1)</script>"
        book_club.save()
        client.force_login(other_user)
        html = _settings_html(client, book_club)
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html

    def test_admin_sees_editor_not_read_only_copy(self, client, user, book_club):
        """Admins keep the editable box and don't get a second copy."""
        book_club.bylaws = "No spoilers."
        book_club.save()
        client.force_login(user)
        html = _settings_html(client, book_club)
        assert 'id="bylaws-form"' in html
        assert 'id="club-bylaws-readonly"' not in html
