"""Bylaws on the read-only Settings page that managers see (issues #586, #667)."""

from http import HTTPStatus

import pytest
from django.urls import reverse


def _settings_html(client, book_club) -> str:
    return client.get(reverse("book_club_config", kwargs={"book_club_id": book_club.id})).content.decode()


@pytest.fixture
def manager(user, other_user, other_membership):
    """other_user, made a manager of the club."""
    other_membership.make_manager(changed_by_user=user)
    return other_user


@pytest.mark.django_db
class TestReadOnlyBylaws:
    """Managers can't edit the settings but read the bylaws there, in the rules card."""

    def test_manager_sees_bylaws(self, client, manager, book_club):
        """Each paragraph shows, as on the Overview tab."""
        book_club.bylaws = "No spoilers.\n\nBring snacks."
        book_club.save()
        client.force_login(manager)
        html = _settings_html(client, book_club)
        assert 'id="how-this-club-works"' in html
        assert 'id="club-bylaws"' in html
        assert "<p>No spoilers.</p>" in html
        assert "<p>Bring snacks.</p>" in html
        assert 'id="bylaws-form"' not in html

    def test_manager_sees_nothing_when_none_set(self, client, manager, book_club):
        """A club without bylaws shows no empty Bylaws row, and no leftover 'No bylaws set'."""
        client.force_login(manager)
        html = _settings_html(client, book_club)
        assert 'id="how-this-club-works"' in html
        assert 'id="club-bylaws"' not in html
        assert "No bylaws set" not in html
        assert "No picture set" not in html
        assert "Danger Zone" not in html

    def test_bylaws_text_is_escaped(self, client, manager, book_club):
        """What an admin types shows as text, never as page markup."""
        book_club.bylaws = "<script>alert(1)</script>"
        book_club.save()
        client.force_login(manager)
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
        assert 'id="how-this-club-works"' not in html

    def test_member_is_sent_to_overview(self, client, other_user, book_club, other_membership):
        """Plain members read the same card on the Overview tab instead."""
        client.force_login(other_user)
        response = client.get(reverse("book_club_config", kwargs={"book_club_id": book_club.id}))
        assert response.status_code == HTTPStatus.FOUND
        assert response.url.endswith("#how-this-club-works")
